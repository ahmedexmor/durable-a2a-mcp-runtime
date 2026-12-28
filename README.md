# durable-a2a-mcp-runtime

**Lightweight SQLite-WAL durable execution runtime for A2A and MCP AI agents: step-level idempotency keys, HITL pause/resume across crashes, FinOps token/cost circuit breakers, retry backoff, and tamper-evident SHA-256 hash-chained JSONL audit trails.**

[![CI](https://github.com/ahmedexmor/durable-a2a-mcp-runtime/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedexmor/durable-a2a-mcp-runtime/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Zero External Runtime Deps](https://img.shields.io/badge/runtime%20deps-stdlib%20only-059669.svg)](pyproject.toml)

> **GitHub Topics:** `a2a-protocol` `model-context-protocol` `mcp` `ai-agents` `durable-execution` `agent-orchestration` `finops` `human-in-the-loop` `sqlite-wal` `audit-log` `python`

---

## Why This Exists

Most AI agent demos work until the first `SIGKILL`, network timeout, or operator approval wait. When a stateless retry loop restarts from step 1, it **silently re-executes side-effecting MCP tool calls**, burns duplicate LLM tokens, and loses audit provenance.

`durable-a2a-mcp-runtime` fills the production middle layer with **zero external infrastructure** (pure Python stdlib + SQLite `WAL` / `synchronous=FULL`):

| Capability | Guarantee |
|---|---|
| **Crash-safe checkpoints** | Every step commits atomically in SQLite WAL (`BEGIN IMMEDIATE` -> `COMMIT`). Surviving process restarts replays completed outputs without re-running tools. |
| **Step & global idempotency** | `idempotency_effects` ledger prevents duplicate side-effects both within retries and across separate task invocations sharing an idempotency key. |
| **HITL pause / resume** | High-impact steps transition tasks cleanly to `input_required`, persist state to disk, and resume from the exact checkpoint once approved or abort cleanly if rejected. |
| **FinOps budget circuit breaker** | Hard caps on `max_tokens`, `max_cost_usd`, and `max_steps` abort execution *before* calling an expensive tool step. |
| **Retry backoff + breaker** | Bounded exponential backoff (optional deterministic jitter) paired with a per-tool 3-state circuit breaker (`CLOSED` / `OPEN` / `HALF_OPEN`). |
| **Hash-chained JSONL audit trail** | Append-only SHA-256 hash chain with built-in `verify_chain()` tamper detection. |

---

## Architecture & Lifecycle

```mermaid
sequenceDiagram
    participant C as A2A Caller / Orchestrator
    participant R as DurableA2ARuntime
    participant S as SQLite WAL CheckpointStore
    participant G as BudgetGuard & CircuitBreaker
    participant T as MCP Tool Handler
    participant A as SHA-256 AuditTrail (JSONL)

    C->>R: run_task(task_id, steps)
    R->>S: ensure_task + set status=working
    R->>A: append task_started / task_resumed
    loop For each StepSpec
        R->>S: check completed step / idempotency_effects
        alt Checkpoint exists
            S-->>R: return cached output (0 tool calls)
            R->>A: append checkpoint_reused
        else New step
            alt requires_approval and pending
                R->>S: persist status=input_required
                R->>A: append task_paused_hitl
                R-->>C: ExecutionOutcome(status=INPUT_REQUIRED)
            else Approved or ungated
                R->>G: assert_can_execute(tokens, cost, steps)
                R->>G: check_allowed(tool_name)
                R->>T: handler(args, idempotency_key)
                T-->>R: ToolResult(output, tokens, cost)
                R->>S: atomic commit (effect + step + budget)
                R->>A: append step_completed
            end
        end
    end
    R->>S: set status=completed
    R-->>C: ExecutionOutcome(status=COMPLETED)
```

---

## Quickstart (Offline, Zero API Keys)

```bash
git clone https://github.com/ahmedexmor/durable-a2a-mcp-runtime.git
cd durable-a2a-mcp-runtime
python -m pip install -e ".[dev]"

# Run the offline HITL + crash-safe restart demo
python -m durable_a2a.demo

# Run the test suite
pytest -v

# Reproduce the crash-recovery benchmark & regenerate chart
python benchmarks/run_benchmark.py

# Static security scan
bandit -q -r src
```

Minimal Python usage:

```python
from durable_a2a import (
    BudgetPolicy,
    DurableA2ARuntime,
    MCPToolRegistry,
    StepSpec,
    ToolResult,
)

registry = MCPToolRegistry()
registry.register(
    "lookup_ticket",
    lambda args, key: ToolResult(output={"ticket": args["id"]}, tokens_used=200, cost_usd=0.002),
)
registry.register(
    "deploy_patch",
    lambda args, key: ToolResult(output={"deployed": True}, tokens_used=150, cost_usd=0.0015),
    side_effecting=True,
)

steps = [
    StepSpec("s1", "lookup_ticket", {"id": "INC-42"}, idempotency_key="inc42:lookup"),
    StepSpec(
        "s2",
        "deploy_patch",
        {"id": "INC-42"},
        idempotency_key="inc42:deploy",
        requires_approval=True,
        approval_reason="Production rollout requires SRE sign-off",
    ),
]

rt = DurableA2ARuntime(
    db_path="state/runtime.db",
    audit_path="state/audit.jsonl",
    registry=registry,
    budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=0.25, max_steps=10),
)

paused = rt.run_task("inc-42", steps)          # status: input_required (pending_step="s2")
rt.approve_step("inc-42", "s2", reviewer="sre-oncall")
done = rt.run_task("inc-42", steps)            # status: completed (reused_checkpoints=1)
valid, count, msg = rt.audit.verify_chain()    # (True, ..., "verified N events")
rt.close()
```

---

## Benchmarks

Generated deterministically by `python benchmarks/run_benchmark.py` (Python 3.14.7, Windows, offline, 100 runs, 5 steps per workflow, injected crash immediately after step 3 commits):

| Metric | Naive Retry Loop | `durable-a2a-mcp-runtime` | Delta |
|---|---:|---:|---:|
| Total tool calls executed | 800 | 500 | -300 |
| Duplicate side-effects | 300 | **0** | **-100.0%** |
| Duplicate call rate | 37.50% | **0.00%** | **-37.50 pp** |
| Checkpoints reused on resume | 0 | 300 | +300 |
| Total tokens billed (synthetic) | 800,000 | 500,000 | **-37.5%** |
| Total cost (synthetic USD) | $8.00 | $5.00 | **-37.5%** |
| Hash-chained audit trails verified | n/a | 100 / 100 | 100% |
| p50 run+crash+resume latency (ms) | 0.002 | 80.061 | SQLite WAL + FULL fsync |
| p95 run+crash+resume latency (ms) | 0.002 | 97.119 | SQLite WAL + FULL fsync |

Real child-process crash verification (`subprocess.run` launching `benchmarks/_crash_worker.py`):

- Phase 1 exit code (crash after step 3): **`137`**
- Phase 2 exit code (fresh OS process resume): **`0`**
- Unique side-effects committed: **`5` / 5**
- Duplicate side-effects across OS process crash: **`0`**

![Crash-Recovery Benchmark](benchmarks/crash_recovery_benchmark.svg)

Full raw artifacts: [`benchmarks/results.json`](benchmarks/results.json) and [`benchmarks/results.md`](benchmarks/results.md).

---

## Project Layout

```text
durable-a2a-mcp-runtime/
  src/durable_a2a/
    models.py         # A2A task states, step specs, budget policy, exceptions
    audit.py          # Append-only SHA-256 hash-chained JSONL audit trail
    guards.py         # BudgetGuard, RetryPolicy, 3-state CircuitBreaker
    store.py          # SQLite WAL CheckpointStore + idempotency ledger
    mcp_registry.py   # Lightweight MCP tool registry & manifest exporter
    runtime.py        # DurableA2ARuntime orchestration & crash-safe resume
    step_executor.py  # Per-step idempotency, HITL, budget & retry executor
    demo.py           # Offline end-to-end HITL + restart CLI demo
  benchmarks/
    run_benchmark.py  # Reproducible 100-run + subprocess crash benchmark
    report.py         # SVG chart & Markdown report formatters
    _crash_worker.py  # Real child process worker for crash verification
    results.json      # Raw benchmark metrics
    results.md        # Markdown benchmark report
    crash_recovery_benchmark.svg
  tests/
    test_runtime.py   # 11 offline unit & integration tests
  .github/workflows/ci.yml
  CITATION.cff
  LICENSE
  NOTICE
  pyproject.toml
```

---

## License & Citation

Licensed under the **Apache License 2.0** ([`LICENSE`](LICENSE), [`NOTICE`](NOTICE)).

If you reference this repository in technical reports or research, see [`CITATION.cff`](CITATION.cff):

- **Author:** Ahmed El Badaoui (`ahmedexmor <ahmedkof2@gmail.com>`)
- **ORCID:** [0009-0006-0365-4589](https://orcid.org/0009-0006-0365-4589)
- **Affiliation:** LAVETE Lab, FST Settat, Universite Hassan 1er

## Roadmap (v0.2)

- Optional PostgreSQL backend implementing the same `CheckpointStore` contract for multi-node workers.
- OpenTelemetry GenAI semantic span exporter (console + OTLP / Langfuse compatible).
- FastAPI HTTP adapter exposing A2A `tasks/send` and `tasks/get` lifecycle endpoints.
