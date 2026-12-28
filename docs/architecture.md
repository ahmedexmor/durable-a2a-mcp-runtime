# Architecture

`durable-a2a-mcp-runtime` provides a single-node, zero-external-dependency durable execution kernel for Agent-to-Agent (A2A) workflows and Model Context Protocol (MCP) tool servers.

## Storage & Atomicity (`store.py`)

SQLite is initialized with:

- `PRAGMA journal_mode=WAL;`
- `PRAGMA synchronous=FULL;`
- `PRAGMA foreign_keys=ON;`
- `PRAGMA busy_timeout=5000;`

Every successful step commits inside a single `BEGIN IMMEDIATE ... COMMIT` transaction updating:

1. `idempotency_effects` (global idempotency key ledger)
2. `steps` (status, serialized output, token/USD usage, attempts)
3. `tasks` (cumulative token budget, USD budget, completed step count)

## Execution Pipeline (`runtime.py` + `step_executor.py`)

1. Replay completed step output from `steps` if present (`0` tool calls).
2. Deduplicate against global `idempotency_effects` if another task already committed the same key.
3. Enforce HITL gate (`requires_approval=True`) by persisting `awaiting_approval` + `input_required`.
4. Enforce `BudgetGuard` (`max_tokens`, `max_cost_usd`, `max_steps`) before invoking the tool.
5. Invoke registered MCP tool under `RetryPolicy` (bounded exponential backoff) and `CircuitBreaker` (`CLOSED` / `OPEN` / `HALF_OPEN`).
6. Commit transaction atomically and append a SHA-256 hash-chained record to `AuditTrail`.

## Multi-Agent A2A + Saga Rollback (`orchestrator.py` + `saga.py`)

`MultiAgentA2AOrchestrator` runs three explicit role handoffs on the shared audit log:

- **Planner:** emits ordered `StepSpec` items for a goal.
- **ToolAgent:** executes the plan via `DurableA2ARuntime`.
- **Verifier:** checks post-conditions; on rejection (or execution failure), `SagaCoordinator` executes registered compensation handlers in strict LIFO order.
