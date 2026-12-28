"""Saga compensation / rollback coordinator for multi-step agent failures."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from .audit import AuditTrail

CompensationFn = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class CompensationRecord:
    """Outcome of a single executed Saga rollback action."""

    step_id: str
    status: str
    error: str | None = None


@dataclass(frozen=True)
class SagaRollbackReport:
    """Summary returned after compensating completed steps in reverse order."""

    task_id: str
    compensated_steps: list[str]
    failed_compensations: list[CompensationRecord] = field(default_factory=list)

    @property
    def fully_compensated(self) -> bool:
        return not self.failed_compensations


class SagaCoordinator:
    """Tracks compensating actions and executes them LIFO on downstream failure."""

    def __init__(self, audit: AuditTrail | None = None) -> None:
        self._handlers: dict[str, CompensationFn] = {}
        self._audit = audit

    def register(self, step_id: str, compensator: CompensationFn) -> None:
        """Bind a rollback handler to a step identifier."""
        self._handlers[step_id] = compensator

    def rollback(
        self,
        *,
        task_id: str,
        completed_step_ids: list[str],
        step_outputs: dict[str, dict[str, Any]],
    ) -> SagaRollbackReport:
        """Execute registered compensators in strict reverse completion order."""
        compensated: list[str] = []
        failures: list[CompensationRecord] = []

        for step_id in reversed(completed_step_ids):
            handler = self._handlers.get(step_id)
            if handler is None:
                continue
            payload = dict(step_outputs.get(step_id, {}))
            try:
                handler(payload)
                compensated.append(step_id)
                if self._audit is not None:
                    self._audit.append(
                        task_id=task_id,
                        event_type="saga_compensated",
                        step_id=step_id,
                        payload={"status": "ok"},
                    )
            except Exception as exc:
                failures.append(CompensationRecord(step_id=step_id, status="failed", error=str(exc)))
                if self._audit is not None:
                    self._audit.append(
                        task_id=task_id,
                        event_type="saga_compensation_failed",
                        step_id=step_id,
                        payload={"error": str(exc)},
                    )

        return SagaRollbackReport(
            task_id=task_id,
            compensated_steps=compensated,
            failed_compensations=failures,
        )
