"""durable-a2a-mcp-runtime public package API."""

from .audit import AuditTrail, GENESIS_HASH
from .guards import BreakerState, BudgetGuard, CircuitBreaker, RetryPolicy
from .mcp_registry import MCPToolRegistry, RegisteredTool
from .models import (
    ApprovalRejectedError,
    ApprovalRequiredError,
    ApprovalStatus,
    AuditEvent,
    BudgetExceededError,
    BudgetPolicy,
    CircuitOpenError,
    ExecutionOutcome,
    RuntimeErrorBase,
    StepSpec,
    StepStatus,
    TaskStatus,
    ToolResult,
)
from .runtime import DurableA2ARuntime
from .store import CheckpointStore

__all__ = [
    "ApprovalRejectedError",
    "ApprovalRequiredError",
    "ApprovalStatus",
    "AuditEvent",
    "AuditTrail",
    "BreakerState",
    "BudgetExceededError",
    "BudgetGuard",
    "BudgetPolicy",
    "CheckpointStore",
    "CircuitBreaker",
    "CircuitOpenError",
    "DurableA2ARuntime",
    "ExecutionOutcome",
    "GENESIS_HASH",
    "MCPToolRegistry",
    "RegisteredTool",
    "RetryPolicy",
    "RuntimeErrorBase",
    "StepSpec",
    "StepStatus",
    "TaskStatus",
    "ToolResult",
]

__version__ = "0.1.0"
