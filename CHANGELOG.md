# Changelog

All notable changes to `durable-a2a-mcp-runtime` are documented here.

## [0.2.0] - 2026-12-28

### Added
- `ModelPricingLedger` (`src/durable_a2a/pricing.py`): per-model input/output token pricing and aggregate spend summary.
- `SagaCoordinator` (`src/durable_a2a/saga.py`): LIFO compensating rollback hooks audited in SHA-256 JSONL trail.
- `MultiAgentA2AOrchestrator` (`src/durable_a2a/orchestrator.py`): `Planner -> ToolAgent -> Verifier` role handoffs with automatic rollback on failure or verifier rejection.
- Unified CLI (`src/durable_a2a/cli.py`): `durable-a2a inspect`, `approve`, `replay`, `verify-audit`, and `chaos-bench`.
- Chaos crash-rate sweep benchmark (`benchmarks/chaos_sweep.py`) measuring `0%`, `25%`, `50%`, and `75%` step kill rates.
- Flashy obsidian-theme SVG assets (`assets/hero-banner.svg`, `assets/demo-terminal.svg`, `assets/badges/`), dark chaos chart, `examples/multi_agent_saga_demo.py`, `docs/architecture.md`, `Makefile`, `SECURITY.md`, `CONTRIBUTING.md`, and issue template.

## [0.1.0] - 2026-12-28

### Added
- SQLite WAL checkpointed runtime (`CheckpointStore`, `DurableA2ARuntime`, `StepExecutor`).
- Step-level and global idempotency ledger (`idempotency_effects`).
- HITL pause/approve/reject lifecycle (`input_required`).
- FinOps `BudgetGuard`, bounded exponential `RetryPolicy`, and 3-state `CircuitBreaker`.
- Append-only SHA-256 hash-chained JSONL `AuditTrail` with `verify_chain()`.
- Offline `pytest` suite including real child-process exit-137 crash recovery.
