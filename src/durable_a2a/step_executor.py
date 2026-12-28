"""Single-step idempotent execution, HITL gating, budget, and retry logic."""

from __future__ import annotations

from typing import Any

from .audit import AuditTrail
from .guards import BudgetGuard, CircuitBreaker, RetryPolicy
from .mcp_registry import MCPToolRegistry
from .models import (
    ApprovalRejectedError,
    ApprovalRequiredError,
    ApprovalStatus,
    CircuitOpenError,
    StepSpec,
    StepStatus,
    TaskStatus,
    ToolResult,
)
from .store import CheckpointStore


class StepExecutor:
    """Executes or replays one checkpointed step with resilience guards."""

    def __init__(
        self,
        *,
        store: CheckpointStore,
        audit: AuditTrail,
        registry: MCPToolRegistry,
        budget_guard: BudgetGuard,
        retry_policy: RetryPolicy,
        circuit_breaker: CircuitBreaker,
        sleep_fn: Any,
    ) -> None:
        self.store = store
        self.audit = audit
        self.registry = registry
        self.budget_guard = budget_guard
        self.retry_policy = retry_policy
        self.circuit_breaker = circuit_breaker
        self._sleep_fn = sleep_fn

    def execute_or_replay(
        self,
        *,
        task_id: str,
        spec: StepSpec,
        prior_outputs: dict[str, dict[str, Any]],
    ) -> tuple[bool, dict[str, Any]]:
        """Return ``(reused_from_checkpoint, output_dict)``."""
        existing = self.store.get_step(task_id, spec.step_id)
        if existing is not None and existing["status"] == StepStatus.COMPLETED.value:
            self.audit.append(
                task_id=task_id,
                event_type="checkpoint_reused",
                step_id=spec.step_id,
                payload={"idempotency_key": spec.idempotency_key},
            )
            return True, existing["output"]

        args = spec.args_builder(prior_outputs) if spec.args_builder else dict(spec.args)

        effect = self.store.get_committed_effect(spec.idempotency_key)
        if effect is not None:
            self.store.commit_step_success(
                task_id=task_id,
                step_id=spec.step_id,
                tool_name=spec.tool_name,
                idempotency_key=spec.idempotency_key,
                args=args,
                output=effect["output"],
                tokens_used=int(effect["tokens_used"]),
                cost_usd=float(effect["cost_usd"]),
                attempts=0,
                charge_budget=False,
            )
            self.audit.append(
                task_id=task_id,
                event_type="idempotent_effect_reused",
                step_id=spec.step_id,
                payload={"idempotency_key": spec.idempotency_key},
            )
            return True, effect["output"]

        self._enforce_hitl(task_id=task_id, spec=spec, args=args)

        task = self.store.get_task(task_id)
        self.budget_guard.assert_can_execute(
            task_id=task_id,
            used_tokens=int(task["total_tokens"]),
            used_cost_usd=float(task["total_cost_usd"]),
            used_steps=int(task["completed_steps_count"]),
            estimated_tokens=spec.estimated_tokens,
            estimated_cost_usd=spec.estimated_cost_usd,
        )

        result, attempts = self._invoke_with_resilience(task_id=task_id, spec=spec, args=args)
        self.store.commit_step_success(
            task_id=task_id,
            step_id=spec.step_id,
            tool_name=spec.tool_name,
            idempotency_key=spec.idempotency_key,
            args=args,
            output=result.output,
            tokens_used=result.tokens_used,
            cost_usd=result.cost_usd,
            attempts=attempts,
            charge_budget=True,
        )
        updated_task = self.store.get_task(task_id)
        self.audit.append(
            task_id=task_id,
            event_type="step_completed",
            step_id=spec.step_id,
            payload={
                "tool": spec.tool_name,
                "idempotency_key": spec.idempotency_key,
                "attempts": attempts,
                "tokens_used": result.tokens_used,
                "cost_usd": round(result.cost_usd, 6),
            },
        )
        self.budget_guard.assert_post_spend(
            task_id=task_id,
            total_tokens=int(updated_task["total_tokens"]),
            total_cost_usd=float(updated_task["total_cost_usd"]),
        )
        return False, result.output

    def _enforce_hitl(self, *, task_id: str, spec: StepSpec, args: dict[str, Any]) -> None:
        if not spec.requires_approval:
            return
        approval = self.store.get_approval(task_id, spec.step_id)
        if approval is None:
            self.store.upsert_step(
                task_id=task_id,
                step_id=spec.step_id,
                tool_name=spec.tool_name,
                idempotency_key=spec.idempotency_key,
                status=StepStatus.AWAITING_APPROVAL,
                args=args,
            )
            self.store.request_approval(task_id, spec.step_id, spec.approval_reason)
            raise ApprovalRequiredError(task_id, spec.step_id, spec.approval_reason)
        if approval["status"] == ApprovalStatus.PENDING.value:
            raise ApprovalRequiredError(task_id, spec.step_id, spec.approval_reason)
        if approval["status"] == ApprovalStatus.REJECTED.value:
            raise ApprovalRejectedError(
                f"step '{spec.step_id}' rejected by {approval.get('reviewer')}"
            )

    def _invoke_with_resilience(
        self,
        *,
        task_id: str,
        spec: StepSpec,
        args: dict[str, Any],
    ) -> tuple[ToolResult, int]:
        tool = self.registry.get(spec.tool_name)
        max_retries = max(0, min(spec.max_retries, self.retry_policy.max_retries))
        attempts = 0
        last_exc: Exception | None = None

        for attempt_idx in range(max_retries + 1):
            self.circuit_breaker.check_allowed(spec.tool_name)
            attempts = attempt_idx + 1
            self.store.upsert_step(
                task_id=task_id,
                step_id=spec.step_id,
                tool_name=spec.tool_name,
                idempotency_key=spec.idempotency_key,
                status=StepStatus.RUNNING,
                args=args,
                attempts=attempts,
            )
            self.audit.append(
                task_id=task_id,
                event_type="step_attempt",
                step_id=spec.step_id,
                payload={"tool": spec.tool_name, "attempt": attempts},
            )
            try:
                result = tool.handler(args, spec.idempotency_key)
                self.circuit_breaker.record_success(spec.tool_name)
                return result, attempts
            except Exception as exc:
                last_exc = exc
                state = self.circuit_breaker.record_failure(spec.tool_name)
                self.store.upsert_step(
                    task_id=task_id,
                    step_id=spec.step_id,
                    tool_name=spec.tool_name,
                    idempotency_key=spec.idempotency_key,
                    status=StepStatus.FAILED,
                    args=args,
                    attempts=attempts,
                    last_error=str(exc),
                )
                self.audit.append(
                    task_id=task_id,
                    event_type="step_failed",
                    step_id=spec.step_id,
                    payload={"attempt": attempts, "error": str(exc), "breaker_state": state.value},
                )
                if state.value == "open":
                    raise CircuitOpenError(
                        f"circuit breaker opened for tool '{spec.tool_name}' after failure: {exc}"
                    ) from exc
                if attempt_idx < max_retries:
                    delay = self.retry_policy.delay_for_attempt(attempt_idx)
                    if delay > 0:
                        self._sleep_fn(delay)

        if last_exc is None:
            raise RuntimeError(f"tool '{spec.tool_name}' failed without capturing an exception")
        self.store.set_task_status(task_id, TaskStatus.FAILED, error=str(last_exc))
        raise last_exc
