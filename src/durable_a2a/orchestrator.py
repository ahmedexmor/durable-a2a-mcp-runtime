"""Multi-agent A2A orchestrator (Planner -> ToolAgent -> Verifier) with Saga rollback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .models import ExecutionOutcome, StepSpec, TaskStatus
from .runtime import DurableA2ARuntime
from .saga import SagaCoordinator, SagaRollbackReport

PlannerFn = Callable[[str, dict[str, Any]], list[StepSpec]]
VerifierFn = Callable[[ExecutionOutcome], tuple[bool, str]]


@dataclass(frozen=True)
class OrchestrationReport:
    """Aggregate result of a Planner -> ToolAgent -> Verifier A2A handoff."""

    task_id: str
    phase: str
    status: TaskStatus
    verified: bool
    verification_note: str
    outcome: ExecutionOutcome
    rollback: SagaRollbackReport | None = None
    role_trace: list[str] = field(default_factory=list)


class MultiAgentA2AOrchestrator:
    """Coordinates Planner, ToolAgent, and Verifier roles on DurableA2ARuntime."""

    def __init__(
        self,
        runtime: DurableA2ARuntime,
        *,
        planner: PlannerFn,
        verifier: VerifierFn,
        saga: SagaCoordinator | None = None,
    ) -> None:
        self.runtime = runtime
        self.planner = planner
        self.verifier = verifier
        self.saga = saga or SagaCoordinator(audit=runtime.audit)

    def execute(
        self,
        task_id: str,
        goal: dict[str, Any],
        *,
        crash_after_step_id: str | None = None,
    ) -> OrchestrationReport:
        """Run Planner -> ToolAgent -> Verifier with automatic Saga rollback on failure."""
        role_trace = ["planner"]
        self.runtime.audit.append(
            task_id=task_id,
            event_type="a2a_role_handoff",
            payload={"from": "caller", "to": "planner"},
        )
        steps = self.planner(task_id, goal)

        role_trace.append("tool_agent")
        self.runtime.audit.append(
            task_id=task_id,
            event_type="a2a_role_handoff",
            payload={"from": "planner", "to": "tool_agent", "planned_steps": len(steps)},
        )
        outcome = self.runtime.run_task(
            task_id,
            steps,
            crash_after_step_id=crash_after_step_id,
        )

        if outcome.status == TaskStatus.INPUT_REQUIRED:
            return OrchestrationReport(
                task_id=task_id,
                phase="awaiting_hitl",
                status=outcome.status,
                verified=False,
                verification_note=f"paused at {outcome.pending_step}",
                outcome=outcome,
                role_trace=role_trace,
            )

        if outcome.status != TaskStatus.COMPLETED:
            rb = self.saga.rollback(
                task_id=task_id,
                completed_step_ids=outcome.completed_steps,
                step_outputs=outcome.step_outputs,
            )
            return OrchestrationReport(
                task_id=task_id,
                phase="rolled_back",
                status=outcome.status,
                verified=False,
                verification_note=outcome.error or "tool execution failed",
                outcome=outcome,
                rollback=rb,
                role_trace=role_trace,
            )

        role_trace.append("verifier")
        self.runtime.audit.append(
            task_id=task_id,
            event_type="a2a_role_handoff",
            payload={"from": "tool_agent", "to": "verifier"},
        )
        verified, note = self.verifier(outcome)
        self.runtime.audit.append(
            task_id=task_id,
            event_type="a2a_verification_result",
            payload={"verified": verified, "note": note},
        )
        if not verified:
            rb = self.saga.rollback(
                task_id=task_id,
                completed_step_ids=outcome.completed_steps,
                step_outputs=outcome.step_outputs,
            )
            self.runtime.store.set_task_status(task_id, TaskStatus.FAILED, error=f"verifier rejected: {note}")
            return OrchestrationReport(
                task_id=task_id,
                phase="verification_rolled_back",
                status=TaskStatus.FAILED,
                verified=False,
                verification_note=note,
                outcome=outcome,
                rollback=rb,
                role_trace=role_trace,
            )

        return OrchestrationReport(
            task_id=task_id,
            phase="completed",
            status=TaskStatus.COMPLETED,
            verified=True,
            verification_note=note,
            outcome=outcome,
            role_trace=role_trace,
        )
