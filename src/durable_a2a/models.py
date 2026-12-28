"""Core data models, enums, and exceptions for durable-a2a-mcp-runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class TaskStatus(str, Enum):
    """A2A-aligned task lifecycle states."""

    SUBMITTED = "submitted"
    WORKING = "working"
    INPUT_REQUIRED = "input_required"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(str, Enum):
    """Durable step execution states."""

    PENDING = "pending"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class ApprovalStatus(str, Enum):
    """Human-in-the-loop (HITL) approval decision states."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class RuntimeErrorBase(RuntimeError):
    """Base exception for durable runtime errors."""


class BudgetExceededError(RuntimeErrorBase):
    """Raised when a task would exceed its token, cost, or step budget."""


class CircuitOpenError(RuntimeErrorBase):
    """Raised when a tool call is blocked by an open circuit breaker."""


class ApprovalRequiredError(RuntimeErrorBase):
    """Raised internally to suspend task execution pending HITL sign-off."""

    def __init__(self, task_id: str, step_id: str, reason: str) -> None:
        super().__init__(f"HITL approval required for task={task_id} step={step_id}: {reason}")
        self.task_id = task_id
        self.step_id = step_id
        self.reason = reason


class ApprovalRejectedError(RuntimeErrorBase):
    """Raised when a human operator rejects a gated step."""


@dataclass(frozen=True)
class BudgetPolicy:
    """Hard FinOps guardrails enforced before every tool step."""

    max_tokens: int = 50_000
    max_cost_usd: float = 1.00
    max_steps: int = 25

    def __post_init__(self) -> None:
        if self.max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        if self.max_cost_usd <= 0.0:
            raise ValueError("max_cost_usd must be positive")
        if self.max_steps <= 0:
            raise ValueError("max_steps must be positive")


@dataclass(frozen=True)
class ToolResult:
    """Structured result returned by an MCP-compatible tool handler."""

    output: dict[str, Any]
    tokens_used: int = 0
    cost_usd: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StepSpec:
    """Declarative specification for one checkpointed agent/MCP step."""

    step_id: str
    tool_name: str
    args: dict[str, Any]
    idempotency_key: str
    estimated_tokens: int = 0
    estimated_cost_usd: float = 0.0
    requires_approval: bool = False
    approval_reason: str = "High-impact action requires operator sign-off"
    max_retries: int = 2
    args_builder: Callable[[dict[str, dict[str, Any]]], dict[str, Any]] | None = None


@dataclass(frozen=True)
class ExecutionOutcome:
    """Summary returned after a run or resume call."""

    task_id: str
    status: TaskStatus
    completed_steps: list[str]
    pending_step: str | None
    total_tokens: int
    total_cost_usd: float
    step_outputs: dict[str, dict[str, Any]]
    reused_checkpoints: int
    error: str | None = None


@dataclass(frozen=True)
class AuditEvent:
    """Single immutable audit trail record."""

    seq: int
    timestamp: float
    task_id: str
    event_type: str
    step_id: str | None
    payload: dict[str, Any]
    prev_hash: str
    event_hash: str
