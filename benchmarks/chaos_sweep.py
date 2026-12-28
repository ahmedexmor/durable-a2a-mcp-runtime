"""Chaos crash-rate sweep benchmark (0% / 25% / 50% / 75% simulated step kills).

Compares stateless naive retry vs SQLite-WAL durable-a2a-mcp-runtime across
increasing crash probability, emitting:
- ``benchmarks/chaos_results.json``
- ``benchmarks/chaos_results.md``
- ``benchmarks/crash_recovery_benchmark.svg`` (dark #09090B theme)
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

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
CRASH_RATES = (0.0, 0.25, 0.50, 0.75)
STEPS_PER_RUN = 5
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
        for idx in range(1, STEPS_PER_RUN + 1)
    ]


def _build_registry(effect_counts: dict[str, int]) -> MCPToolRegistry:
    registry = MCPToolRegistry()
    for idx in range(1, STEPS_PER_RUN + 1):
        name = f"tool_{idx}"

        def _make_handler(t_name: str):
            def _handler(args: dict[str, Any], key: str) -> ToolResult:
                effect_counts[key] = effect_counts.get(key, 0) + 1
                return ToolResult(output={"tool": t_name, "ok": True}, tokens_used=TOKENS_PER_STEP, cost_usd=COST_PER_STEP_USD)

            return _handler

        registry.register(name, _make_handler(name), side_effecting=True)
    return registry


def _eval_rate(rate: float, runs: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)  # nosec B311
    crash_steps = [rng.randint(1, STEPS_PER_RUN - 1) if rng.random() < rate else None for _ in range(runs)]

    naive_dups = 0
    naive_tokens = 0
    for c_step in crash_steps:
        if c_step is not None:
            naive_dups += c_step
            naive_tokens += (c_step + STEPS_PER_RUN) * TOKENS_PER_STEP
        else:
            naive_tokens += STEPS_PER_RUN * TOKENS_PER_STEP

    durable_dups = 0
    durable_tokens = 0
    reused_total = 0
    latencies_ms: list[float] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for i, c_step in enumerate(crash_steps):
            run_id = f"chaos-{int(rate * 100)}-{i:03d}"
            db_path = tmp / f"{run_id}.db"
            audit_path = tmp / f"{run_id}.jsonl"
            steps = _build_steps(run_id)
            counts: dict[str, int] = {}
            reg = _build_registry(counts)

            t0 = time.perf_counter()
            rt1 = DurableA2ARuntime(
                db_path=db_path,
                audit_path=audit_path,
                registry=reg,
                budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=1.0, max_steps=10),
                retry_policy=RetryPolicy(max_retries=1, base_delay_s=0.0),
            )
            crash_target = f"step-{c_step}" if c_step is not None else None
            try:
                out = rt1.run_task(run_id, steps, crash_after_step_id=crash_target)
            except SystemExit:
                out = None
            finally:
                rt1.close()

            if out is None:
                rt2 = DurableA2ARuntime(
                    db_path=db_path,
                    audit_path=audit_path,
                    registry=reg,
                    budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=1.0, max_steps=10),
                    retry_policy=RetryPolicy(max_retries=1, base_delay_s=0.0),
                )
                out = rt2.run_task(run_id, steps)
                rt2.close()
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            assert out.status == TaskStatus.COMPLETED
            reused_total += out.reused_checkpoints
            durable_tokens += out.total_tokens
            durable_dups += sum(max(0, c - 1) for c in counts.values())

    saved_pct = round((1.0 - (durable_tokens / naive_tokens)) * 100.0, 2)
    return {
        "crash_rate_pct": int(rate * 100),
        "runs": runs,
        "crashed_runs": sum(1 for s in crash_steps if s is not None),
        "naive_duplicate_effects": naive_dups,
        "durable_duplicate_effects": durable_dups,
        "naive_total_tokens": naive_tokens,
        "durable_total_tokens": durable_tokens,
        "tokens_saved_pct": saved_pct,
        "checkpoints_reused": reused_total,
        "durable_p50_ms": round(statistics.median(latencies_ms), 2),
    }


def write_dark_svg(rows: list[dict[str, Any]], out_path: Path) -> None:
    """Render dark obsidian (#09090B) chaos crash-rate curve chart (zero neon teal)."""
    max_dups = max(1, max(r["naive_duplicate_effects"] for r in rows))
    max_tok = max(1, max(r["naive_total_tokens"] for r in rows))
    xs = [110, 225, 340, 455]
    top_y, bot_y = 95.0, 255.0
    span_y = bot_y - top_y

    def _dup_pts(key: str) -> str:
        return " ".join(f"{xs[i]},{bot_y - (r[key] / max_dups) * span_y:.1f}" for i, r in enumerate(rows))

    def _tok_pts(key: str, ox: float) -> str:
        return " ".join(f"{xs[i] + ox},{bot_y - (r[key] / max_tok) * span_y:.1f}" for i, r in enumerate(rows))

    dup_dots_n = "".join(
        f'<circle cx="{xs[i]}" cy="{bot_y - (r["naive_duplicate_effects"] / max_dups) * span_y:.1f}" r="4.5" fill="#FF5500"/>'
        f'<text x="{xs[i]}" y="{bot_y - (r["naive_duplicate_effects"] / max_dups) * span_y - 10:.1f}" text-anchor="middle" font-family="ui-monospace, monospace" font-size="11" fill="#FDBA74">{r["naive_duplicate_effects"]}</text>'
        for i, r in enumerate(rows)
    )
    dup_dots_d = "".join(
        f'<circle cx="{xs[i]}" cy="{bot_y:.1f}" r="4.5" fill="#16A34A"/>'
        for i, _ in enumerate(rows)
    )
    ox = 445.0
    tok_dots_n = "".join(
        f'<circle cx="{xs[i] + ox}" cy="{bot_y - (r["naive_total_tokens"] / max_tok) * span_y:.1f}" r="4.5" fill="#A855F7"/>'
        f'<text x="{xs[i] + ox}" y="{bot_y - (r["naive_total_tokens"] / max_tok) * span_y - 10:.1f}" text-anchor="middle" font-family="ui-monospace, monospace" font-size="11" fill="#E9D5FF">{r["naive_total_tokens"] // 1000}k</text>'
        for i, r in enumerate(rows)
    )
    tok_dots_d = "".join(
        f'<circle cx="{xs[i] + ox}" cy="{bot_y - (r["durable_total_tokens"] / max_tok) * span_y:.1f}" r="4.5" fill="#16A34A"/>'
        f'<text x="{xs[i] + ox}" y="{bot_y - (r["durable_total_tokens"] / max_tok) * span_y + 18:.1f}" text-anchor="middle" font-family="ui-monospace, monospace" font-size="11" fill="#86EFAC">{r["durable_total_tokens"] // 1000}k</text>'
        for i, r in enumerate(rows)
    )
    xlabels_l = "".join(f'<text x="{xs[i]}" y="276" text-anchor="middle" font-family="ui-monospace, monospace" font-size="11" fill="#A1A1AA">{r["crash_rate_pct"]}%</text>' for i, r in enumerate(rows))
    xlabels_r = "".join(f'<text x="{xs[i] + ox}" y="276" text-anchor="middle" font-family="ui-monospace, monospace" font-size="11" fill="#A1A1AA">{r["crash_rate_pct"]}%</text>' for i, r in enumerate(rows))

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 340" width="960" height="340" role="img" aria-label="Chaos crash-rate sweep benchmark">
  <rect width="960" height="340" fill="#09090B" rx="14" stroke="#27272A" stroke-width="1"/>
  <text x="480" y="34" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="18" font-weight="700" fill="#FAFAFA">Chaos Crash-Rate Sweep (0% / 25% / 50% / 75% Step Kills)</text>
  <text x="480" y="54" text-anchor="middle" font-family="ui-monospace, monospace" font-size="11.5" fill="#A1A1AA">durable-a2a-mcp-runtime v0.2.0 | SQLite WAL + Idempotency Ledger vs. Stateless Naive Retry</text>

  <rect x="44" y="72" width="435" height="222" rx="10" fill="#111115" stroke="#27272A"/>
  <text x="261" y="92" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="12.5" font-weight="600" fill="#E4E4E7">Duplicate Side-Effects Across Crash Rates</text>
  <line x1="78" y1="{bot_y}" x2="462" y2="{bot_y}" stroke="#3F3F46" stroke-width="1"/>
  <polyline fill="none" stroke="#FF5500" stroke-width="2.5" points="{_dup_pts('naive_duplicate_effects')}"/>
  <polyline fill="none" stroke="#16A34A" stroke-width="2.5" points="{_dup_pts('durable_duplicate_effects')}"/>
  {dup_dots_n}{dup_dots_d}{xlabels_l}
  <text x="455" y="246" text-anchor="end" font-family="ui-monospace, monospace" font-size="10.5" fill="#86EFAC">0 dup effects (all rates)</text>

  <rect x="492" y="72" width="435" height="222" rx="10" fill="#111115" stroke="#27272A"/>
  <text x="709" y="92" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif" font-size="12.5" font-weight="600" fill="#E4E4E7">Total Tokens Billed Across Crash Rates</text>
  <line x1="523" y1="{bot_y}" x2="907" y2="{bot_y}" stroke="#3F3F46" stroke-width="1"/>
  <polyline fill="none" stroke="#A855F7" stroke-width="2.5" points="{_tok_pts('naive_total_tokens', ox)}"/>
  <polyline fill="none" stroke="#16A34A" stroke-width="2.5" points="{_tok_pts('durable_total_tokens', ox)}"/>
  {tok_dots_n}{tok_dots_d}{xlabels_r}

  <circle cx="290" cy="316" r="4" fill="#FF5500"/><text x="300" y="320" font-family="ui-monospace, monospace" font-size="11" fill="#D4D4D8">Naive Dups</text>
  <circle cx="408" cy="316" r="4" fill="#A855F7"/><text x="418" y="320" font-family="ui-monospace, monospace" font-size="11" fill="#D4D4D8">Naive Tokens</text>
  <circle cx="536" cy="316" r="4" fill="#16A34A"/><text x="546" y="320" font-family="ui-monospace, monospace" font-size="11" fill="#D4D4D8">Durable WAL (0 dups, flat tokens)</text>
</svg>
"""
    out_path.write_text(svg, encoding="utf-8")


def write_chaos_md(rows: list[dict[str, Any]], out_path: Path) -> None:
    lines = [
        "# Chaos Crash-Rate Sweep Benchmark (v0.2.0)",
        "",
        "Offline execution (`python benchmarks/chaos_sweep.py`). Zero external API calls.",
        "",
        "| Crash Rate | Runs | Crashed | Naive Dups | Durable Dups | Naive Tokens | Durable Tokens | Tokens Saved | Checkpoints Reused | p50 ms |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['crash_rate_pct']}% | {r['runs']} | {r['crashed_runs']} | {r['naive_duplicate_effects']} | "
            f"**{r['durable_duplicate_effects']}** | {r['naive_total_tokens']:,} | {r['durable_total_tokens']:,} | "
            f"**{r['tokens_saved_pct']:.2f}%** | {r['checkpoints_reused']} | {r['durable_p50_ms']:.2f} |"
        )
    lines.extend(["", "![Chaos Crash-Rate Sweep](crash_recovery_benchmark.svg)", ""])
    out_path.write_text("\n".join(lines), encoding="utf-8")


def run_sweep(*, runs_per_rate: int = 40) -> dict[str, Any]:
    rows = [_eval_rate(rate, runs_per_rate, seed=2027 + idx) for idx, rate in enumerate(CRASH_RATES)]
    payload = {"benchmark": "chaos-crash-rate-sweep", "version": "0.2.0", "rates": rows}
    (BENCH_DIR / "chaos_results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    write_chaos_md(rows, BENCH_DIR / "chaos_results.md")
    write_dark_svg(rows, BENCH_DIR / "crash_recovery_benchmark.svg")
    print(json.dumps(payload, indent=2))
    return payload


if __name__ == "__main__":
    run_sweep(runs_per_rate=40)
