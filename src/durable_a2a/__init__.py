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
from .orchestrator import MultiAgentA2AOrchestrator, OrchestrationReport
from .pricing import DEFAULT_RATES, ModelPricingLedger, ModelRate
from .runtime import DurableA2ARuntime
from .saga import CompensationRecord, SagaCoordinator, SagaRollbackReport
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
    "CompensationRecord",
    "DEFAULT_RATES",
    "DurableA2ARuntime",
    "ExecutionOutcome",
    "GENESIS_HASH",
    "MCPToolRegistry",
    "ModelPricingLedger",
    "ModelRate",
    "MultiAgentA2AOrchestrator",
    "OrchestrationReport",
    "RegisteredTool",
    "RetryPolicy",
    "RuntimeErrorBase",
    "SagaCoordinator",
    "SagaRollbackReport",
    "StepSpec",
    "StepStatus",
    "TaskStatus",
    "ToolResult",
]

__version__ = "0.2.0"
