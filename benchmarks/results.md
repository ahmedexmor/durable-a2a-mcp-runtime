# Crash-Recovery & Duplicate-Tool-Call Benchmark

Generated deterministically by `python benchmarks/run_benchmark.py` (offline, zero external API calls).

## Configuration

- Runs per mode: **100**
- Workflow steps per run: **5**
- Fault injection: crash immediately after **step 3** commits, then restart fresh worker
- Synthetic cost model: **1,000 tokens** / **$0.01** per tool step

## Results Summary

| Metric | Naive Retry Loop | `durable-a2a-mcp-runtime` | Delta |
|---|---:|---:|---:|
| Total tool calls executed | 800 | 500 | -300 |
| Duplicate side-effects | 300 | **0** | **-100.0%** |
| Duplicate call rate | 37.50% | **0.00%** | **-37.50 pp** |
| Checkpoints reused on resume | 0 | 300 | +300 |
| Total tokens billed | 800,000 | 500,000 | **-37.5%** |
| Total synthetic cost (USD) | $8.00 | $5.00 | **-37.5%** |
| Hash-chained audit trails verified | n/a | 100/100 | 100% |
| p50 run+crash+resume latency (ms) | 0.002 | 80.061 | SQLite WAL overhead |
| p95 run+crash+resume latency (ms) | 0.002 | 97.119 | SQLite WAL overhead |

## Real Child-Process Crash Verification (`subprocess.run`)

- Phase 1 exit code (`SIGKILL_137` simulated via `SystemExit(137)`): **137**
- Phase 2 resume exit code: **0**
- Unique side-effects committed: **5** / 5
- Total tool invocations across both OS processes: **5**
- Duplicate side-effects across OS process crash: **0**

![Crash Recovery Benchmark](crash_recovery_benchmark.svg)
