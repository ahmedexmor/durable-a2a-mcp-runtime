<p align="center">
  <img src="assets/hero-banner.svg" alt="durable-a2a-mcp-runtime hero banner" width="100%" />
</p>

<p align="center">
  <img src="assets/badges/tests.svg" alt="tests: 15 pass" />
  <img src="assets/badges/license.svg" alt="license: Apache-2.0" />
  <img src="assets/badges/python.svg" alt="python: 3.11+" />
  <img src="assets/badges/chaos-verified.svg" alt="chaos: 0 dup effects" />
</p>

**Durable AI agent runtime for A2A (agent-to-agent) orchestration and MCP (Model Context Protocol) tool execution.** Built on pure Python stdlib and SQLite WAL (`synchronous=FULL`) for crash-safe checkpoints, idempotency keys, HITL (human-in-the-loop) pause/resume, Saga rollbacks, FinOps model pricing caps, and SHA-256 hash-chained JSONL audit trails.

> **SEO Keywords / Topics:** `durable-ai-agent-runtime` `a2a-protocol` `model-context-protocol` `mcp` `agent-orchestration` `human-in-the-loop` `saga-rollback` `sqlite-wal` `crash-recovery` `finops` `audit-log` `python`

---

<p align="center">
  <img src="assets/demo-terminal.svg" alt="durable-a2a-mcp-runtime CLI demo terminal" width="100%" />
</p>

## 30-Second Quickstart (Offline, Zero API Keys)

```bash
git clone https://github.com/ahmedexmor/durable-a2a-mcp-runtime.git
cd durable-a2a-mcp-runtime
python -m pip install -e ".[dev]"

# 1. Run HITL pause -> simulated restart -> resume demo
python -m durable_a2a.demo

# 2. Run multi-agent Planner -> ToolAgent -> Verifier + Saga LIFO rollback demo
python examples/multi_agent_saga_demo.py

# 3. Verify tests, static security scan, and chaos crash-rate sweep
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

---

## Chaos Crash-Rate Sweep (`0% / 25% / 50% / 75%` Step Kills)

<p align="center">
  <img src="benchmarks/crash_recovery_benchmark.svg" alt="Chaos crash-rate sweep benchmark chart" width="100%" />
</p>

Generated deterministically by `python benchmarks/chaos_sweep.py` (`40` runs per crash rate, `5` steps/run, `1,000` tokens/step, offline SQLite WAL `synchronous=FULL`):

| Crash Rate | Runs | Crashed | Naive Dups | Durable Dups | Naive Tokens | Durable Tokens | Tokens Saved | Checkpoints Reused | p50 ms |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `0%` | 40 | 0 | 0 | **0** | 200,000 | 200,000 | 0.00% | 0 | 65.65 |
| `25%` | 40 | 10 | 28 | **0** | 228,000 | 200,000 | **12.28%** | 28 | 67.27 |
| `50%` | 40 | 19 | 50 | **0** | 250,000 | 200,000 | **20.00%** | 50 | 68.98 |
| `75%` | 40 | 28 | 77 | **0** | 277,000 | 200,000 | **27.80%** | 77 | 73.92 |

Single-point fixed-crash benchmark (`100` runs, deterministic crash after step 3 of 5, `benchmarks/results.json`):

- **Duplicate side-effects:** `300` (naive `37.50%`) vs **`0`** (durable `0.00%`)
- **Synthetic token spend:** `800,000` (`$8.00`) vs **`500,000`** (`$5.00`, **`-37.5%`**)
- **OS child-process crash test (`benchmarks/_crash_worker.py`):** Phase 1 exit **`137`**, Phase 2 exit **`0`**, `5/5` unique effects, **`0` duplicate side-effects**

---

## How It Compares (Qualitative Architecture Comparison)

| Capability | Naive Retry Loop | `durable-a2a-mcp-runtime` | LangGraph Checkpointers | Temporal |
|---|---|---|---|---|
| Zero external infra / daemon | Yes | **Yes (stdlib + SQLite WAL)** | Optional SQLite | No (cluster/server) |
| Global idempotency ledger | No | **Yes (`idempotency_effects`)** | App-managed | Activity-scoped |
| Built-in HITL `input_required` | No | **Yes (disk-backed)** | Yes (interrupts) | Yes (signals) |
| Multi-agent Saga LIFO rollback | No | **Yes (`SagaCoordinator`)** | App-managed | Manual saga pattern |
| Per-model USD pricing ledger | No | **Yes (`ModelPricingLedger`)** | External | External |
| Tamper-evident SHA-256 audit | No | **Yes (`verify_chain()`)** | External | Event history (no JSONL chain) |
| Best fit | Prototypes | **Single-node / edge / embedded A2A+MCP** | Stateful LLM graphs | Distributed enterprise fleets |

---

## Architecture (`docs/architecture.md`)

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

---

## FAQ

**Does `durable-a2a-mcp-runtime` require an OpenAI, Anthropic, or Gemini API key?**  
No. All tests, demos, examples, and chaos benchmarks run 100% offline with zero external runtime dependencies.

**How does it survive an OS crash (`kill -9` / `exit 137`) without duplicate side-effects?**  
SQLite runs in `WAL` mode with `synchronous=FULL`. Each step commits its `idempotency_effects` row, step output, and task budget totals inside one atomic `BEGIN IMMEDIATE ... COMMIT` transaction. On restart, already-committed steps replay from disk without invoking the tool handler again.

**Is the SQLite backend suitable for multi-node distributed clusters?**  
v0.2 targets single-node, edge, CI, and embedded agent runtimes. For horizontally scaled workers, implement the same `CheckpointStore` contract on PostgreSQL or pair with a distributed orchestrator.

---

## Verified Agentic AI Engineering Suite

Part of a 6-repo cleanroom portfolio by [Ahmed El Badaoui](https://aelbadaoui.com):

| # | Repository | Domain | Status |
|---|---|---|---|
| 1 | `acl-graphrag-bench` | Multi-tenant GraphRAG ACL-leak benchmark & Postgres RLS | Local / Launching |
| 2 | **`durable-a2a-mcp-runtime`** | **Durable A2A/MCP runtime, Saga rollback, FinOps caps** | **This repo (v0.2.0)** |
| 3 | `dotnet-mcp-guardrails` | `.NET 8` ASP.NET Core MCP security middleware (OWASP ASI) | Local / Launching |
| 4 | `agentsec-ci-gate` | OWASP `ASI01-ASI10` CI/CD scanner emitting SARIF 2.1.0 | Local / Launching |
| 5 | `eu-ai-act-agent-gate` | EU AI Act / ISO 42001 / NIST AI RMF compliance-as-code | Local / Launching |
| 6 | `sovereign-rag-blueprint` | Air-gapped sovereign LLM + `pgvector` Compose & VRAM CLI | Local / Launching |

---

## License, Security & Citation

- **License:** [Apache License 2.0](LICENSE) ([`NOTICE`](NOTICE))
- **Security:** See [`SECURITY.md`](SECURITY.md) | **Contributing:** [`CONTRIBUTING.md`](CONTRIBUTING.md) | **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)
- **Author:** [Ahmed El Badaoui](https://aelbadaoui.com) (`ahmedexmor <ahmedkof2@gmail.com>`, ORCID [`0009-0006-0365-4589`](https://orcid.org/0009-0006-0365-4589))
- **Citation:** See [`CITATION.cff`](CITATION.cff)
