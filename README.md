<div align="center">

```text
  .---------------------------------------------------.
  |  [KILL -9]  //  DURABLE A2A + MCP LEDGER          |
  |  step-1 [COMMITTED] -> step-2 [COMMITTED] -> XXX  |
  |  reboot -> replay from WAL -> step-3 [DONE]       |
  |  duplicate side-effects: 0   |   SHA-256 intact   |
  '---------------------------------------------------'
```

# durable-a2a-mcp-runtime

**`kill -9` your AI agent mid-flight. Watch it wake up with zero amnesia and zero double-charges.**

A crash-proof, pure-stdlib Python runtime for **A2A** (agent-to-agent) orchestration and **MCP** (Model Context Protocol) tool execution — backed by SQLite WAL (`synchronous=FULL`), idempotency ledgers, HITL pause/resume, LIFO Saga rollbacks, FinOps caps, and a SHA-256 hash-chained audit trail.

[![Tests 15/15](https://img.shields.io/badge/pytest-15%2F15_passed-3B5E42?style=flat-square)](#chaos--crash-recovery-verification)
[![Chaos 0 Dups](https://img.shields.io/badge/dup_side--effects-0-8B2635?style=flat-square)](#chaos--crash-recovery-verification)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-2C3539?style=flat-square)](#quickstart)
[![License Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-5C4B3B?style=flat-square)](./LICENSE)

</div>

---

## Why Agents Need a Ledger, Not a Prayer

A naive retry loop thinks a crashed process is a fresh start. So it emails the customer twice, charges the card twice, and lights your token budget on fire.

`durable-a2a-mcp-runtime` treats every tool call like a bank entry: each step commits its `idempotency_effects` row, output, and token spend inside **one atomic SQLite WAL transaction (`BEGIN IMMEDIATE ... COMMIT`)**. Pull the plug (`exit 137`), reboot, and already-committed steps replay straight from disk without touching the tool twice.

## What Survives the Crash

| Safety Gear | How It Works |
| --- | --- |
| **Crash-safe checkpoints** | SQLite WAL (`synchronous=FULL`) — zero external daemon, zero Redis, zero cluster |
| **Global idempotency ledger** | `idempotency_effects` guarantees `0` duplicate side-effects across restarts |
| **Human-in-the-loop pause** | Disk-backed `input_required` state waits calmly until an operator approves |
| **LIFO Saga rollback** | `SagaCoordinator` unwinds completed steps in reverse order if verification fails |
| **FinOps budget caps** | `ModelPricingLedger` tracks per-model spend so loops cannot drain the wallet |
| **Tamper-evident audit** | SHA-256 hash-chained JSONL trail verified offline with `verify_chain()` |

## Quickstart (100% Offline, Zero API Keys)

<p align="center">
  <img src="assets/demo-terminal.svg" alt="durable-a2a-mcp-runtime CLI demo terminal" width="100%" />
</p>

```bash
git clone https://github.com/ahmedexmor/durable-a2a-mcp-runtime.git
cd durable-a2a-mcp-runtime
python -m pip install -e ".[dev]"

# 1. HITL pause -> simulated restart -> resume
python -m durable_a2a.demo

# 2. Multi-agent Planner -> ToolAgent -> Verifier + LIFO Saga rollback
python examples/multi_agent_saga_demo.py

# 3. Run the 15-test suite and chaos crash-rate sweep
pytest -v && bandit -q -r src
python benchmarks/chaos_sweep.py
```

CLI subcommands (`durable-a2a`):

```bash
durable-a2a inspect      --db state/runtime.db --task-id inc-8842
durable-a2a approve      --db state/runtime.db --audit state/audit.jsonl --task-id inc-8842 --step-id step-3 --reviewer sre-oncall
durable-a2a replay       --db state/runtime.db --task-id inc-8842
durable-a2a verify-audit --audit state/audit.jsonl
durable-a2a chaos-bench  --runs 40
```

## Architecture

```mermaid
sequenceDiagram
    participant P as Planner Agent
    participant O as MultiAgentA2AOrchestrator
    participant R as DurableA2ARuntime
    participant S as SQLite WAL Store
    participant V as Verifier Agent
    participant G as SagaCoordinator
    participant A as SHA-256 AuditTrail

    P->>O: plan(goal) -> [StepSpec...]
    O->>R: run_task(task_id, steps)
    loop Each StepSpec
        R->>S: check checkpoint / idempotency_effects
        R->>S: BEGIN IMMEDIATE -> commit effect + step + budget -> COMMIT
        R->>A: append hash-chained event
    end
    R-->>O: ExecutionOutcome
    O->>V: verify(outcome)
    alt Verification fails
        O->>G: rollback(completed_steps LIFO)
        G->>A: append saga_compensated events
    end
```

<details>
<summary><strong>Chaos & Crash-Recovery Verification</strong> (<code>15/15 pytest</code> · <code>0</code> duplicate side-effects · up to <code>27.80%</code> tokens saved)</summary>

<p align="center">
  <img src="benchmarks/crash_recovery_benchmark.svg" alt="Chaos crash-rate sweep benchmark chart" width="100%" />
</p>

Deterministic `python benchmarks/chaos_sweep.py` (`40` runs per crash rate, `5` steps/run, `1,000` tokens/step, offline SQLite WAL `synchronous=FULL`):

| Crash Rate | Runs | Crashed | Naive Dups | Durable Dups | Naive Tokens | Durable Tokens | Tokens Saved | Checkpoints Reused | p50 ms |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `0%` | 40 | 0 | 0 | **0** | 200,000 | 200,000 | 0.00% | 0 | 65.65 |
| `25%` | 40 | 10 | 28 | **0** | 228,000 | 200,000 | **12.28%** | 28 | 67.27 |
| `50%` | 40 | 19 | 50 | **0** | 250,000 | 200,000 | **20.00%** | 50 | 68.98 |
| `75%` | 40 | 28 | 77 | **0** | 277,000 | 200,000 | **27.80%** | 77 | 73.92 |

Fixed-crash benchmark (`100` runs, deterministic crash after step 3 of 5, `benchmarks/results.json`):
- **Duplicate side-effects:** `300` (naive `37.50%`) vs **`0`** (durable `0.00%`)
- **Synthetic token spend:** `800,000` (`$8.00`) vs **`500,000`** (`$5.00`, **`-37.5%`**)
- **OS child-process crash test (`benchmarks/_crash_worker.py`):** Phase 1 exit **`137`**, Phase 2 exit **`0`**, `5/5` unique effects, **`0` duplicate side-effects**

### Comparison

| Capability | Naive Retry Loop | `durable-a2a-mcp-runtime` | LangGraph Checkpointers | Temporal |
|---|---|---|---|---|
| Zero external infra / daemon | Yes | **Yes (stdlib + SQLite WAL)** | Optional SQLite | No (cluster/server) |
| Global idempotency ledger | No | **Yes (`idempotency_effects`)** | App-managed | Activity-scoped |
| Built-in HITL `input_required` | No | **Yes (disk-backed)** | Yes (interrupts) | Yes (signals) |
| Multi-agent Saga LIFO rollback | No | **Yes (`SagaCoordinator`)** | App-managed | Manual saga pattern |
| Per-model USD pricing ledger | No | **Yes (`ModelPricingLedger`)** | External | External |
| Tamper-evident SHA-256 audit | No | **Yes (`verify_chain()`)** | External | Event history (no JSONL chain) |
| Best fit | Prototypes | **Single-node / edge / embedded A2A+MCP** | Stateful LLM graphs | Distributed enterprise fleets |

</details>

## License, Security & Citation

- **License:** [Apache License 2.0](./LICENSE) ([`NOTICE`](./NOTICE)) · **Security:** [`SECURITY.md`](./SECURITY.md) · **Contributing:** [`CONTRIBUTING.md`](./CONTRIBUTING.md) · **Changelog:** [`CHANGELOG.md`](./CHANGELOG.md) · **Citation:** [`CITATION.cff`](./CITATION.cff)
- **Author:** [Ahmed El Badaoui](https://aelbadaoui.com) (`ahmedexmor <ahmedkof2@gmail.com>`, ORCID [`0009-0006-0365-4589`](https://orcid.org/0009-0006-0365-4589))
