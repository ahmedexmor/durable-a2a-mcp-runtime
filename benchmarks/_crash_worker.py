"""Child worker invoked by run_benchmark.py to prove cross-process WAL recovery."""

from __future__ import annotations

import sys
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


def main() -> None:
    db_path = Path(sys.argv[1])
    audit_path = Path(sys.argv[2])
    ledger_path = Path(sys.argv[3])
    mode = sys.argv[4]

    registry = MCPToolRegistry()
    for idx in range(1, 6):
        name = f"tool_{idx}"

        def _make_handler(t_name: str):
            def _handler(args: dict[str, Any], idempotency_key: str) -> ToolResult:
                with ledger_path.open("a", encoding="utf-8") as handle:
                    handle.write(f"{idempotency_key}\n")
                    handle.flush()
                return ToolResult(output={"tool": t_name, "ok": True}, tokens_used=100, cost_usd=0.001)

            return _handler

        registry.register(name, _make_handler(name), side_effecting=True)

    steps = [
        StepSpec(
            step_id=f"step-{idx}",
            tool_name=f"tool_{idx}",
            args={"idx": idx},
            idempotency_key=f"subproc-task:step-{idx}",
            estimated_tokens=100,
            estimated_cost_usd=0.001,
        )
        for idx in range(1, 6)
    ]

    rt = DurableA2ARuntime(
        db_path=db_path,
        audit_path=audit_path,
        registry=registry,
        budget=BudgetPolicy(max_tokens=5_000, max_cost_usd=0.5, max_steps=10),
        retry_policy=RetryPolicy(max_retries=1, base_delay_s=0.0),
    )
    try:
        if mode == "crash":
            rt.run_task("subproc-task", steps, crash_after_step_id="step-3")
        else:
            outcome = rt.run_task("subproc-task", steps)
            assert outcome.status == TaskStatus.COMPLETED
    finally:
        rt.close()


if __name__ == "__main__":
    main()
