"""SQLite WAL-checkpointed durable A2A / MCP execution runtime."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .audit import AuditTrail
from .guards import BudgetGuard, CircuitBreaker, RetryPolicy
from .mcp_registry import MCPToolRegistry
from .models import (
    ApprovalRejectedError,
    ApprovalRequiredError,
    ApprovalStatus,
    BudgetExceededError,
    BudgetPolicy,
    CircuitOpenError,
    ExecutionOutcome,
    StepSpec,
    TaskStatus,
)
from .step_executor import StepExecutor
from .store import CheckpointStore


class DurableA2ARuntime:
    """Executes multi-step A2A/MCP workflows with crash recovery and HITL gating.

    Guarantees:
    - Idempotent step execution keyed by ``StepSpec.idempotency_key``.
    - Atomic SQLite WAL commit of tool effect + step output + budget totals.
    - Hard FinOps abort before breaching token, USD cost, or step limits.
    - Clean HITL pause (``input_required``) and restart-safe resume.
    - Bounded retry with exponential backoff and per-tool circuit breaker.
    - Append-only SHA-256 hash-chained JSONL audit trail.
    """

    def __init__(
        self,
        *,
        db_path: str | Path,
        audit_path: str | Path,
        registry: MCPToolRegistry,
        budget: BudgetPolicy | None = None,
        retry_policy: RetryPolicy | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        sleep_fn: Any = time.sleep,
    ) -> None:
        self.store = CheckpointStore(db_path)
        self.audit = AuditTrail(audit_path)
        self.registry = registry
        self.budget_policy = budget or BudgetPolicy()
        self.budget_guard = BudgetGuard(self.budget_policy)
        self.retry_policy = retry_policy or RetryPolicy()
        self.circuit_breaker = circuit_breaker or CircuitBreaker()
        self._sleep_fn = sleep_fn
        self._executor = StepExecutor(
            store=self.store,
            audit=self.audit,
            registry=self.registry,
            budget_guard=self.budget_guard,
            retry_policy=self.retry_policy,
            circuit_breaker=self.circuit_breaker,
            sleep_fn=self._sleep_fn,
        )

    def close(self) -> None:
        """Close the SQLite checkpoint store."""
        self.store.close()

    def approve_step(
        self,
        task_id: str,
        step_id: str,
        *,
        reviewer: str,
        note: str = "",
    ) -> None:
        """Approve a paused HITL step so the next ``run_task`` executes it."""
        self.store.resolve_approval(
            task_id=task_id,
            step_id=step_id,
            decision=ApprovalStatus.APPROVED,
            reviewer=reviewer,
            note=note,
        )
        self.audit.append(
            task_id=task_id,
            event_type="hitl_approved",
            step_id=step_id,
            payload={"reviewer": reviewer, "note": note},
        )

    def reject_step(
        self,
        task_id: str,
        step_id: str,
        *,
        reviewer: str,
        note: str = "",
    ) -> None:
        """Reject a paused HITL step and mark the task failed."""
        self.store.resolve_approval(
            task_id=task_id,
            step_id=step_id,
            decision=ApprovalStatus.REJECTED,
            reviewer=reviewer,
            note=note,
        )
        self.store.set_task_status(task_id, TaskStatus.FAILED, error=f"rejected by {reviewer}: {note}")
        self.audit.append(
            task_id=task_id,
            event_type="hitl_rejected",
            step_id=step_id,
            payload={"reviewer": reviewer, "note": note},
        )

    def run_task(
        self,
        task_id: str,
        steps: list[StepSpec],
        *,
        crash_after_step_id: str | None = None,
    ) -> ExecutionOutcome:
        """Execute or resume a durable A2A task from its latest SQLite checkpoint."""
        task = self.store.ensure_task(task_id)
        prior_status = TaskStatus(task["status"])
        self.store.set_task_status(task_id, TaskStatus.WORKING)
        event_type = "task_started" if prior_status == TaskStatus.SUBMITTED else "task_resumed"
        self.audit.append(task_id=task_id, event_type=event_type, payload={"step_count": len(steps)})

        step_outputs: dict[str, dict[str, Any]] = {}
        completed_ids: list[str] = []
        reused_checkpoints = 0

        try:
            for spec in steps:
                reused, output = self._executor.execute_or_replay(
                    task_id=task_id,
                    spec=spec,
                    prior_outputs=step_outputs,
                )
                step_outputs[spec.step_id] = output
                completed_ids.append(spec.step_id)
                if reused:
                    reused_checkpoints += 1
                if crash_after_step_id is not None and spec.step_id == crash_after_step_id:
                    self.audit.append(
                        task_id=task_id,
                        event_type="simulated_crash",
                        step_id=spec.step_id,
                        payload={"signal": "SIGKILL_137"},
                    )
                    raise SystemExit(137)

            self.store.set_task_status(task_id, TaskStatus.COMPLETED)
            final_task = self.store.get_task(task_id)
            self.audit.append(
                task_id=task_id,
                event_type="task_completed",
                payload={
                    "total_tokens": final_task["total_tokens"],
                    "total_cost_usd": round(float(final_task["total_cost_usd"]), 6),
                    "reused_checkpoints": reused_checkpoints,
                },
            )
            return ExecutionOutcome(
                task_id=task_id,
                status=TaskStatus.COMPLETED,
                completed_steps=completed_ids,
                pending_step=None,
                total_tokens=int(final_task["total_tokens"]),
                total_cost_usd=round(float(final_task["total_cost_usd"]), 6),
                step_outputs=step_outputs,
                reused_checkpoints=reused_checkpoints,
            )

        except ApprovalRequiredError as exc:
            self.store.set_task_status(task_id, TaskStatus.INPUT_REQUIRED, error=exc.reason)
            self.audit.append(
                task_id=task_id,
                event_type="task_paused_hitl",
                step_id=exc.step_id,
                payload={"reason": exc.reason},
            )
            cur = self.store.get_task(task_id)
            return ExecutionOutcome(
                task_id=task_id,
                status=TaskStatus.INPUT_REQUIRED,
                completed_steps=completed_ids,
                pending_step=exc.step_id,
                total_tokens=int(cur["total_tokens"]),
                total_cost_usd=round(float(cur["total_cost_usd"]), 6),
                step_outputs=step_outputs,
                reused_checkpoints=reused_checkpoints,
                error=exc.reason,
            )

        except (BudgetExceededError, CircuitOpenError, ApprovalRejectedError) as exc:
            self.store.set_task_status(task_id, TaskStatus.FAILED, error=str(exc))
            self.audit.append(
                task_id=task_id,
                event_type="task_aborted",
                payload={"error_type": type(exc).__name__, "message": str(exc)},
            )
            cur = self.store.get_task(task_id)
            return ExecutionOutcome(
                task_id=task_id,
                status=TaskStatus.FAILED,
                completed_steps=completed_ids,
                pending_step=None,
                total_tokens=int(cur["total_tokens"]),
                total_cost_usd=round(float(cur["total_cost_usd"]), 6),
                step_outputs=step_outputs,
                reused_checkpoints=reused_checkpoints,
                error=str(exc),
            )
