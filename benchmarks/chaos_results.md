# Chaos Crash-Rate Sweep Benchmark (v0.2.0)

Offline execution (`python benchmarks/chaos_sweep.py`). Zero external API calls.

| Crash Rate | Runs | Crashed | Naive Dups | Durable Dups | Naive Tokens | Durable Tokens | Tokens Saved | Checkpoints Reused | p50 ms |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0% | 40 | 0 | 0 | **0** | 200,000 | 200,000 | **0.00%** | 0 | 65.65 |
| 25% | 40 | 10 | 28 | **0** | 228,000 | 200,000 | **12.28%** | 28 | 67.27 |
| 50% | 40 | 19 | 50 | **0** | 250,000 | 200,000 | **20.00%** | 50 | 68.98 |
| 75% | 40 | 28 | 77 | **0** | 277,000 | 200,000 | **27.80%** | 77 | 73.92 |

![Chaos Crash-Rate Sweep](crash_recovery_benchmark.svg)
