"""FinOps budget guards, retry backoff policy, and circuit breaker."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from enum import Enum

from .models import BudgetExceededError, BudgetPolicy, CircuitOpenError


class BreakerState(str, Enum):
    """Standard three-state circuit breaker."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class RetryPolicy:
    """Bounded exponential backoff policy with optional deterministic jitter."""

    max_retries: int = 2
    base_delay_s: float = 0.05
    max_delay_s: float = 1.0
    jitter: bool = False
    rng_seed: int = 42

    def __post_init__(self) -> None:
        self._rng = random.Random(self.rng_seed)  # nosec B311

    def delay_for_attempt(self, attempt_index: int) -> float:
        """Compute backoff delay in seconds for a 0-based retry index."""
        raw = min(self.max_delay_s, self.base_delay_s * (2 ** attempt_index))
        if not self.jitter:
            return raw
        return raw * (0.5 + 0.5 * self._rng.random())


class CircuitBreaker:
    """Per-tool circuit breaker to halt cascading external MCP failures."""

    def __init__(
        self,
        failure_threshold: int = 3,
        recovery_timeout_s: float = 30.0,
    ) -> None:
        if failure_threshold <= 0:
            raise ValueError("failure_threshold must be positive")
        if recovery_timeout_s < 0:
            raise ValueError("recovery_timeout_s must be non-negative")
        self.failure_threshold = failure_threshold
        self.recovery_timeout_s = recovery_timeout_s
        self._state: dict[str, BreakerState] = {}
        self._failures: dict[str, int] = {}
        self._opened_at: dict[str, float] = {}

    def state_of(self, tool_name: str) -> BreakerState:
        """Return current breaker state, transitioning OPEN -> HALF_OPEN when elapsed."""
        current = self._state.get(tool_name, BreakerState.CLOSED)
        if current == BreakerState.OPEN:
            opened_at = self._opened_at.get(tool_name, 0.0)
            if (time.monotonic() - opened_at) >= self.recovery_timeout_s:
                self._state[tool_name] = BreakerState.HALF_OPEN
                return BreakerState.HALF_OPEN
        return current

    def check_allowed(self, tool_name: str) -> None:
        """Raise CircuitOpenError if tool invocations are currently blocked."""
        state = self.state_of(tool_name)
        if state == BreakerState.OPEN:
            raise CircuitOpenError(f"circuit breaker is OPEN for tool '{tool_name}'")

    def record_success(self, tool_name: str) -> None:
        """Close the circuit and reset consecutive failure count."""
        self._state[tool_name] = BreakerState.CLOSED
        self._failures[tool_name] = 0
        self._opened_at.pop(tool_name, None)

    def record_failure(self, tool_name: str) -> BreakerState:
        """Increment consecutive failure count and open circuit at threshold."""
        count = self._failures.get(tool_name, 0) + 1
        self._failures[tool_name] = count
        if count >= self.failure_threshold or self._state.get(tool_name) == BreakerState.HALF_OPEN:
            self._state[tool_name] = BreakerState.OPEN
            self._opened_at[tool_name] = time.monotonic()
        return self._state.get(tool_name, BreakerState.CLOSED)


class BudgetGuard:
    """Enforces hard token, USD cost, and step-count caps prior to execution."""

    def __init__(self, policy: BudgetPolicy) -> None:
        self.policy = policy

    def assert_can_execute(
        self,
        *,
        task_id: str,
        used_tokens: int,
        used_cost_usd: float,
        used_steps: int,
        estimated_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
    ) -> None:
        """Abort before calling a tool if the projected spend breaches policy."""
        if (used_steps + 1) > self.policy.max_steps:
            raise BudgetExceededError(
                f"task={task_id} step budget exceeded: {used_steps + 1} > {self.policy.max_steps}"
            )
        projected_tokens = used_tokens + max(0, estimated_tokens)
        if projected_tokens > self.policy.max_tokens:
            raise BudgetExceededError(
                f"task={task_id} token budget exceeded: {projected_tokens} > {self.policy.max_tokens}"
            )
        projected_cost = round(used_cost_usd + max(0.0, estimated_cost_usd), 8)
        if projected_cost > self.policy.max_cost_usd:
            raise BudgetExceededError(
                f"task={task_id} cost budget exceeded: ${projected_cost:.4f} > ${self.policy.max_cost_usd:.4f}"
            )

    def assert_post_spend(
        self,
        *,
        task_id: str,
        total_tokens: int,
        total_cost_usd: float,
    ) -> None:
        """Abort immediately after a step if actual reported spend breaches policy."""
        if total_tokens > self.policy.max_tokens:
            raise BudgetExceededError(
                f"task={task_id} actual token spend exceeded: {total_tokens} > {self.policy.max_tokens}"
            )
        if round(total_cost_usd, 8) > self.policy.max_cost_usd:
            raise BudgetExceededError(
                f"task={task_id} actual cost spend exceeded: ${total_cost_usd:.4f} > ${self.policy.max_cost_usd:.4f}"
            )
