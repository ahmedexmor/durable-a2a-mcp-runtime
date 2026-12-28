"""v0.2 tests: pricing ledger, Saga rollback, multi-agent orchestrator, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from durable_a2a import (
    BudgetPolicy,
    DurableA2ARuntime,
    MCPToolRegistry,
    ModelPricingLedger,
    MultiAgentA2AOrchestrator,
    SagaCoordinator,
    StepSpec,
    TaskStatus,
    ToolResult,
)
from durable_a2a.cli import main as cli_main


def test_model_pricing_ledger_exact_cost_and_summary() -> None:
    ledger = ModelPricingLedger()
    c1 = ledger.record_usage("gpt-4o-mini", input_tokens=100_000, output_tokens=50_000)
    c2 = ledger.record_usage("local-vllm", input_tokens=20_000, output_tokens=10_000)
    assert c1 == pytest.approx(0.045)
    assert c2 == 0.0
    summary = ledger.summary()
    assert summary["total_input_tokens"] == 120_000
    assert summary["total_output_tokens"] == 60_000
    assert summary["total_cost_usd"] == pytest.approx(0.045)

    ledger.register_rate("custom-model", input_usd_per_1m=1.0, output_usd_per_1m=2.0)
    assert ledger.estimate_cost_usd("custom-model", input_tokens=500_000, output_tokens=250_000) == pytest.approx(1.0)


def test_saga_rollback_executes_lifo_and_logs_audit(tmp_path: Path) -> None:
    order: list[str] = []
    registry = MCPToolRegistry()
    registry.register("s1", lambda a, k: ToolResult(output={"res": "r1"}), side_effecting=True)
    registry.register("s2", lambda a, k: ToolResult(output={"res": "r2"}), side_effecting=True)
    registry.register("s3", lambda a, k: ToolResult(output={"res": "r3"}), side_effecting=True)

    rt = DurableA2ARuntime(
        db_path=tmp_path / "saga.db",
        audit_path=tmp_path / "saga.jsonl",
        registry=registry,
        budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=1.0, max_steps=10),
    )
    saga = SagaCoordinator(audit=rt.audit)
    saga.register("step-1", lambda out: order.append(f"undo:{out['res']}"))
    saga.register("step-2", lambda out: order.append(f"undo:{out['res']}"))
    saga.register("step-3", lambda out: order.append(f"undo:{out['res']}"))

    orch = MultiAgentA2AOrchestrator(
        rt,
        planner=lambda tid, g: [
            StepSpec("step-1", "s1", {}, f"{tid}:1"),
            StepSpec("step-2", "s2", {}, f"{tid}:2"),
            StepSpec("step-3", "s3", {}, f"{tid}:3"),
        ],
        verifier=lambda out: (False, "post-condition mismatch"),
        saga=saga,
    )
    report = orch.execute("t-saga", {"goal": "deploy"})
    valid, _, _ = rt.audit.verify_chain()
    rt.close()

    assert report.phase == "verification_rolled_back"
    assert report.status == TaskStatus.FAILED
    assert report.verified is False
    assert report.role_trace == ["planner", "tool_agent", "verifier"]
    assert order == ["undo:r3", "undo:r2", "undo:r1"]
    assert valid is True


def test_multi_agent_orchestrator_happy_path(tmp_path: Path) -> None:
    registry = MCPToolRegistry()
    registry.register("plan_tool", lambda a, k: ToolResult(output={"ok": True}, tokens_used=120, cost_usd=0.001))
    rt = DurableA2ARuntime(
        db_path=tmp_path / "ok.db",
        audit_path=tmp_path / "ok.jsonl",
        registry=registry,
    )
    orch = MultiAgentA2AOrchestrator(
        rt,
        planner=lambda tid, g: [StepSpec("s1", "plan_tool", g, f"{tid}:s1")],
        verifier=lambda out: (bool(out.step_outputs["s1"]["ok"]), "verified"),
    )
    report = orch.execute("t-ok", {"env": "staging"})
    rt.close()

    assert report.phase == "completed"
    assert report.status == TaskStatus.COMPLETED
    assert report.verified is True
    assert report.role_trace == ["planner", "tool_agent", "verifier"]


def test_cli_inspect_approve_replay_and_verify_audit(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db_path = tmp_path / "cli.db"
    audit_path = tmp_path / "cli.jsonl"
    registry = MCPToolRegistry()
    registry.register("lookup", lambda a, k: ToolResult(output={"ticket": 7}, tokens_used=50, cost_usd=0.0005))
    registry.register("deploy", lambda a, k: ToolResult(output={"done": True}, tokens_used=80, cost_usd=0.0008))
    steps = [
        StepSpec("s1", "lookup", {}, "cli:s1"),
        StepSpec("s2", "deploy", {}, "cli:s2", requires_approval=True),
    ]

    rt = DurableA2ARuntime(db_path=db_path, audit_path=audit_path, registry=registry)
    paused = rt.run_task("cli-task", steps)
    assert paused.status == TaskStatus.INPUT_REQUIRED
    rt.close()

    assert cli_main(["inspect", "--db", str(db_path), "--task-id", "cli-task"]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["status"] == "input_required"
    assert inspected["completed_steps"] == ["s1"]

    assert (
        cli_main(
            [
                "approve",
                "--db",
                str(db_path),
                "--audit",
                str(audit_path),
                "--task-id",
                "cli-task",
                "--step-id",
                "s2",
                "--reviewer",
                "oncall-sre",
            ]
        )
        == 0
    )
    _ = capsys.readouterr()

    rt2 = DurableA2ARuntime(db_path=db_path, audit_path=audit_path, registry=registry)
    done = rt2.run_task("cli-task", steps)
    rt2.close()
    assert done.status == TaskStatus.COMPLETED

    assert cli_main(["replay", "--db", str(db_path), "--task-id", "cli-task"]) == 0
    replayed = json.loads(capsys.readouterr().out)
    assert len(replayed["steps"]) == 2

    assert cli_main(["verify-audit", "--audit", str(audit_path)]) == 0
    ver = json.loads(capsys.readouterr().out)
    assert ver["valid"] is True
