"""Reproducible crash-recovery and duplicate-tool-call benchmark.

Compares:
1. ``naive_retry``: stateless loop that restarts from step 1 after a crash.
2. ``durable_a2a_runtime``: SQLite WAL-checkpointed runtime with idempotency keys.

Outputs:
- ``benchmarks/results.json``
- ``benchmarks/results.md``
- ``benchmarks/crash_recovery_benchmark.svg``
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from report import write_markdown_report, write_svg_chart  # noqa: E402

from durable_a2a import (  # noqa: E402
    BudgetPolicy,
    DurableA2ARuntime,
    MCPToolRegistry,
    RetryPolicy,
    StepSpec,
    TaskStatus,
    ToolResult,
)

BENCH_DIR = Path(__file__).resolve().parent
NUM_RUNS = 100
STEPS_PER_WORKFLOW = 5
CRASH_AFTER_STEP_INDEX = 2  # Crash after step 3 of 5 commits (steps 1..3 completed).
TOKENS_PER_STEP = 1000
COST_PER_STEP_USD = 0.01


def _build_steps(run_id: str) -> list[StepSpec]:
    return [
        StepSpec(
            step_id=f"step-{idx}",
            tool_name=f"tool_{idx}",
            args={"run_id": run_id, "step": idx},
            idempotency_key=f"{run_id}:step-{idx}",
            estimated_tokens=TOKENS_PER_STEP,
            estimated_cost_usd=COST_PER_STEP_USD,
        )
        for idx in range(1, STEPS_PER_WORKFLOW + 1)
    ]


def _build_registry(effect_counts: dict[str, int]) -> MCPToolRegistry:
    registry = MCPToolRegistry()
    for idx in range(1, STEPS_PER_WORKFLOW + 1):
        tool_name = f"tool_{idx}"

        def _make_handler(t_name: str):
            def _handler(args: dict[str, Any], idempotency_key: str) -> ToolResult:
                effect_counts[idempotency_key] = effect_counts.get(idempotency_key, 0) + 1
                return ToolResult(
                    output={"tool": t_name, "run_id": args["run_id"], "ok": True},
                    tokens_used=TOKENS_PER_STEP,
                    cost_usd=COST_PER_STEP_USD,
                )

            return _handler

        registry.register(tool_name, _make_handler(tool_name), side_effecting=True)
    return registry


def run_naive_baseline(num_runs: int) -> dict[str, Any]:
    """Simulate a stateless agent loop restarting from step 1 on every crash."""
    dup_calls = 0
    total_calls = 0
    total_tokens = 0
    total_cost = 0.0
    latencies_ms: list[float] = []

    for i in range(num_runs):
        run_id = f"naive-{i:04d}"
        effect_counts: dict[str, int] = {}
        t0 = time.perf_counter()

        # Attempt 1 executes steps 1..3 then crashes abruptly.
        for idx in range(1, CRASH_AFTER_STEP_INDEX + 2):
            key = f"{run_id}:step-{idx}"
            effect_counts[key] = effect_counts.get(key, 0) + 1
            total_calls += 1
            total_tokens += TOKENS_PER_STEP
            total_cost += COST_PER_STEP_USD

        # Attempt 2 has no durable checkpoint, so it re-executes steps 1..5.
        for idx in range(1, STEPS_PER_WORKFLOW + 1):
            key = f"{run_id}:step-{idx}"
            effect_counts[key] = effect_counts.get(key, 0) + 1
            total_calls += 1
            total_tokens += TOKENS_PER_STEP
            total_cost += COST_PER_STEP_USD

        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        dup_calls += sum(max(0, c - 1) for c in effect_counts.values())

    return {
        "mode": "naive_retry",
        "runs": num_runs,
        "steps_per_run": STEPS_PER_WORKFLOW,
        "crash_after_step": CRASH_AFTER_STEP_INDEX + 1,
        "total_tool_calls": total_calls,
        "duplicate_side_effects": dup_calls,
        "duplicate_rate_pct": round((dup_calls / total_calls) * 100.0, 2),
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost, 4),
        "avg_tokens_per_run": round(total_tokens / num_runs, 1),
        "avg_cost_per_run_usd": round(total_cost / num_runs, 4),
        "p50_ms": round(statistics.median(latencies_ms), 3),
        "p95_ms": round(sorted(latencies_ms)[int(len(latencies_ms) * 0.95) - 1], 3),
    }


def run_durable_suite(num_runs: int) -> dict[str, Any]:
    """Run durable-a2a-mcp-runtime with injected crash + fresh WAL restart."""
    dup_calls = 0
    total_calls = 0
    total_tokens = 0
    total_cost = 0.0
    reused_total = 0
    audit_verified_runs = 0
    latencies_ms: list[float] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for i in range(num_runs):
            run_id = f"durable-{i:04d}"
            db_path = tmp / f"{run_id}.db"
            audit_path = tmp / f"{run_id}.jsonl"
            steps = _build_steps(run_id)
            effect_counts: dict[str, int] = {}
            registry = _build_registry(effect_counts)

            t0 = time.perf_counter()
            rt1 = DurableA2ARuntime(
                db_path=db_path,
                audit_path=audit_path,
                registry=registry,
                budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=1.0, max_steps=10),
                retry_policy=RetryPolicy(max_retries=1, base_delay_s=0.0),
            )
            try:
                rt1.run_task(run_id, steps, crash_after_step_id=f"step-{CRASH_AFTER_STEP_INDEX + 1}")
            except SystemExit:
                pass
            finally:
                rt1.close()

            rt2 = DurableA2ARuntime(
                db_path=db_path,
                audit_path=audit_path,
                registry=registry,
                budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=1.0, max_steps=10),
                retry_policy=RetryPolicy(max_retries=1, base_delay_s=0.0),
            )
            outcome = rt2.run_task(run_id, steps)
            valid, _, _ = rt2.audit.verify_chain()
            rt2.close()
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            assert outcome.status == TaskStatus.COMPLETED, f"expected COMPLETED, got {outcome.status}"
            if valid:
                audit_verified_runs += 1
            reused_total += outcome.reused_checkpoints
            total_calls += sum(effect_counts.values())
            dup_calls += sum(max(0, c - 1) for c in effect_counts.values())
            total_tokens += outcome.total_tokens
            total_cost += outcome.total_cost_usd

    sorted_lat = sorted(latencies_ms)
    return {
        "mode": "durable_a2a_runtime",
        "runs": num_runs,
        "steps_per_run": STEPS_PER_WORKFLOW,
        "crash_after_step": CRASH_AFTER_STEP_INDEX + 1,
        "total_tool_calls": total_calls,
        "duplicate_side_effects": dup_calls,
        "duplicate_rate_pct": round((dup_calls / total_calls) * 100.0, 2),
        "reused_checkpoints": reused_total,
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost, 4),
        "avg_tokens_per_run": round(total_tokens / num_runs, 1),
        "avg_cost_per_run_usd": round(total_cost / num_runs, 4),
        "audit_chains_verified": audit_verified_runs,
        "p50_ms": round(statistics.median(latencies_ms), 3),
        "p95_ms": round(sorted_lat[int(len(sorted_lat) * 0.95) - 1], 3),
    }


def run_subprocess_crash_check() -> dict[str, Any]:
    """Spawn a real child Python process that exits with 137 mid-workflow, then resume."""
    worker_script = BENCH_DIR / "_crash_worker.py"
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        db_path = tmp / "subproc.db"
        audit_path = tmp / "subproc.jsonl"
        ledger_path = tmp / "effects.jsonl"

        proc1 = subprocess.run(
            [sys.executable, str(worker_script), str(db_path), str(audit_path), str(ledger_path), "crash"],
            check=False,
            capture_output=True,
            text=True,
        )
        proc2 = subprocess.run(
            [sys.executable, str(worker_script), str(db_path), str(audit_path), str(ledger_path), "resume"],
            check=False,
            capture_output=True,
            text=True,
        )
        lines = [ln.strip() for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        counts: dict[str, int] = {}
        for key in lines:
            counts[key] = counts.get(key, 0) + 1
        dups = sum(max(0, c - 1) for c in counts.values())
        return {
            "phase1_exit_code": proc1.returncode,
            "phase2_exit_code": proc2.returncode,
            "unique_effects": len(counts),
            "total_invocations": len(lines),
            "duplicate_side_effects": dups,
        }


def main() -> None:
    naive = run_naive_baseline(NUM_RUNS)
    durable = run_durable_suite(NUM_RUNS)
    subproc = run_subprocess_crash_check()

    payload = {
        "benchmark": "crash-recovery-and-duplicate-tool-calls",
        "python_version": sys.version.split()[0],
        "naive_retry": naive,
        "durable_a2a_runtime": durable,
        "subprocess_crash_check": subproc,
    }
    (BENCH_DIR / "results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_markdown_report(
        payload,
        BENCH_DIR / "results.md",
        tokens_per_step=TOKENS_PER_STEP,
        cost_per_step_usd=COST_PER_STEP_USD,
        steps_per_workflow=STEPS_PER_WORKFLOW,
    )
    write_svg_chart(naive, durable, BENCH_DIR / "crash_recovery_benchmark.svg", num_runs=NUM_RUNS)
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
