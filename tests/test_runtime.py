"""Offline pytest suite for durable-a2a-mcp-runtime."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from durable_a2a import (
    AuditTrail,
    BreakerState,
    BudgetPolicy,
    CircuitBreaker,
    DurableA2ARuntime,
    MCPToolRegistry,
    RetryPolicy,
    StepSpec,
    TaskStatus,
    ToolResult,
)
from durable_a2a.demo import main as demo_main


def _make_counter_registry(calls: dict[str, int], fail_times: dict[str, int] | None = None) -> MCPToolRegistry:
    registry = MCPToolRegistry()
    remaining_fails = dict(fail_times or {})

    for name in ("lookup", "draft", "deploy", "flaky", "expensive"):
        def _make_handler(tool_name: str):
            def _handler(args: dict[str, Any], idempotency_key: str) -> ToolResult:
                calls[idempotency_key] = calls.get(idempotency_key, 0) + 1
                if remaining_fails.get(tool_name, 0) > 0:
                    remaining_fails[tool_name] -= 1
                    raise RuntimeError(f"transient failure in {tool_name}")
                tokens = int(args.get("tokens", 100))
                cost = float(args.get("cost_usd", 0.001))
                return ToolResult(output={"tool": tool_name, "echo": args}, tokens_used=tokens, cost_usd=cost)

            return _handler

        registry.register(name, _make_handler(name), side_effecting=(name == "deploy"))
    return registry


def test_crash_recovery_zero_duplicate_side_effects(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls)
    db_path = tmp_path / "rt.db"
    audit_path = tmp_path / "audit.jsonl"

    steps = [
        StepSpec("s1", "lookup", {"ticket": 1}, "t1:s1", estimated_tokens=100, estimated_cost_usd=0.001),
        StepSpec("s2", "draft", {"ticket": 1}, "t1:s2", estimated_tokens=100, estimated_cost_usd=0.001),
        StepSpec("s3", "deploy", {"ticket": 1}, "t1:s3", estimated_tokens=100, estimated_cost_usd=0.001),
    ]

    rt1 = DurableA2ARuntime(db_path=db_path, audit_path=audit_path, registry=registry)
    with pytest.raises(SystemExit) as exc_info:
        rt1.run_task("t1", steps, crash_after_step_id="s2")
    assert exc_info.value.code == 137
    rt1.close()

    rt2 = DurableA2ARuntime(db_path=db_path, audit_path=audit_path, registry=registry)
    outcome = rt2.run_task("t1", steps)
    valid, count, _ = rt2.audit.verify_chain()
    rt2.close()

    assert outcome.status == TaskStatus.COMPLETED
    assert outcome.reused_checkpoints == 2
    assert calls == {"t1:s1": 1, "t1:s2": 1, "t1:s3": 1}
    assert outcome.total_tokens == 300
    assert valid is True
    assert count >= 6


def test_hitl_pause_approve_and_resume_across_restart(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls)
    db_path = tmp_path / "hitl.db"
    audit_path = tmp_path / "hitl.jsonl"

    steps = [
        StepSpec("s1", "lookup", {}, "hitl:s1"),
        StepSpec("s2", "deploy", {}, "hitl:s2", requires_approval=True, approval_reason="prod rollout"),
    ]

    rt1 = DurableA2ARuntime(db_path=db_path, audit_path=audit_path, registry=registry)
    paused = rt1.run_task("hitl", steps)
    assert paused.status == TaskStatus.INPUT_REQUIRED
    assert paused.pending_step == "s2"
    assert calls == {"hitl:s1": 1}
    rt1.close()

    # Re-running before approval remains paused without re-calling s1.
    rt2 = DurableA2ARuntime(db_path=db_path, audit_path=audit_path, registry=registry)
    still_paused = rt2.run_task("hitl", steps)
    assert still_paused.status == TaskStatus.INPUT_REQUIRED
    assert still_paused.reused_checkpoints == 1
    assert calls == {"hitl:s1": 1}

    rt2.approve_step("hitl", "s2", reviewer="lead-sre", note="approved")
    done = rt2.run_task("hitl", steps)
    rt2.close()

    assert done.status == TaskStatus.COMPLETED
    assert done.reused_checkpoints == 1
    assert calls == {"hitl:s1": 1, "hitl:s2": 1}


def test_hitl_rejection_blocks_side_effect(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls)
    rt = DurableA2ARuntime(db_path=tmp_path / "rej.db", audit_path=tmp_path / "rej.jsonl", registry=registry)
    steps = [StepSpec("s1", "deploy", {}, "rej:s1", requires_approval=True)]

    paused = rt.run_task("rej", steps)
    assert paused.status == TaskStatus.INPUT_REQUIRED
    rt.reject_step("rej", "s1", reviewer="secops", note="unsafe window")
    rejected = rt.run_task("rej", steps)
    rt.close()

    assert rejected.status == TaskStatus.FAILED
    assert calls == {}


def test_budget_cap_aborts_before_runaway_spend(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls)
    rt = DurableA2ARuntime(
        db_path=tmp_path / "bud.db",
        audit_path=tmp_path / "bud.jsonl",
        registry=registry,
        budget=BudgetPolicy(max_tokens=250, max_cost_usd=0.01, max_steps=5),
    )
    steps = [
        StepSpec("s1", "lookup", {"tokens": 100, "cost_usd": 0.001}, "b:s1", estimated_tokens=100, estimated_cost_usd=0.001),
        StepSpec("s2", "expensive", {"tokens": 500, "cost_usd": 0.05}, "b:s2", estimated_tokens=500, estimated_cost_usd=0.05),
    ]

    outcome = rt.run_task("b", steps)
    rt.close()

    assert outcome.status == TaskStatus.FAILED
    assert "budget exceeded" in (outcome.error or "").lower()
    assert calls == {"b:s1": 1}  # Expensive step never executed!


def test_retry_backoff_succeeds_after_transient_failure(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls, fail_times={"flaky": 2})
    sleeps: list[float] = []
    rt = DurableA2ARuntime(
        db_path=tmp_path / "retry.db",
        audit_path=tmp_path / "retry.jsonl",
        registry=registry,
        retry_policy=RetryPolicy(max_retries=2, base_delay_s=0.05, max_delay_s=0.5),
        circuit_breaker=CircuitBreaker(failure_threshold=5),
        sleep_fn=sleeps.append,
    )
    steps = [StepSpec("s1", "flaky", {}, "r:s1", max_retries=2)]
    outcome = rt.run_task("r", steps)
    rt.close()

    assert outcome.status == TaskStatus.COMPLETED
    assert calls == {"r:s1": 3}
    assert sleeps == [0.05, 0.1]


def test_circuit_breaker_opens_and_blocks_next_call(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls, fail_times={"flaky": 10})
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout_s=60.0)
    rt = DurableA2ARuntime(
        db_path=tmp_path / "cb.db",
        audit_path=tmp_path / "cb.jsonl",
        registry=registry,
        retry_policy=RetryPolicy(max_retries=3, base_delay_s=0.0),
        circuit_breaker=breaker,
    )
    steps = [StepSpec("s1", "flaky", {}, "cb:s1", max_retries=3)]
    outcome = rt.run_task("cb", steps)
    rt.close()

    assert outcome.status == TaskStatus.FAILED
    assert breaker.state_of("flaky") == BreakerState.OPEN
    assert calls == {"cb:s1": 2}


def test_global_idempotency_key_deduplicates_across_tasks(tmp_path: Path) -> None:
    calls: dict[str, int] = {}
    registry = _make_counter_registry(calls)
    rt = DurableA2ARuntime(db_path=tmp_path / "idem.db", audit_path=tmp_path / "idem.jsonl", registry=registry)

    out1 = rt.run_task("task-a", [StepSpec("s1", "deploy", {"env": "prod"}, "shared-deploy-key")])
    out2 = rt.run_task("task-b", [StepSpec("s1", "deploy", {"env": "prod"}, "shared-deploy-key")])
    rt.close()

    assert out1.status == TaskStatus.COMPLETED
    assert out2.status == TaskStatus.COMPLETED
    assert out2.reused_checkpoints == 1
    assert calls == {"shared-deploy-key": 1}


def test_audit_trail_detects_tampering(tmp_path: Path) -> None:
    audit_path = tmp_path / "tamper.jsonl"
    trail = AuditTrail(audit_path)
    trail.append("t1", "task_started", {"step_count": 2})
    trail.append("t1", "step_completed", {"tool": "lookup"}, step_id="s1")

    valid, count, _ = trail.verify_chain()
    assert valid is True
    assert count == 2

    lines = audit_path.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[1])
    rec["payload"]["tool"] = "evil_tool"
    lines[1] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    tampered_valid, _, msg = trail.verify_chain()
    assert tampered_valid is False
    assert "tampered" in msg.lower()


def test_real_subprocess_crash_and_resume(tmp_path: Path) -> None:
    worker = Path(__file__).resolve().parent.parent / "benchmarks" / "_crash_worker.py"
    db_path = tmp_path / "sub.db"
    audit_path = tmp_path / "sub.jsonl"
    ledger_path = tmp_path / "effects.txt"

    p1 = subprocess.run(
        [sys.executable, str(worker), str(db_path), str(audit_path), str(ledger_path), "crash"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert p1.returncode == 137

    p2 = subprocess.run(
        [sys.executable, str(worker), str(db_path), str(audit_path), str(ledger_path), "resume"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert p2.returncode == 0

    invocations = [ln.strip() for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(invocations) == 5
    assert len(set(invocations)) == 5


def test_invalid_budget_raises() -> None:
    with pytest.raises(ValueError):
        BudgetPolicy(max_tokens=0)
    with pytest.raises(ValueError):
        BudgetPolicy(max_cost_usd=-1.0)


def test_demo_runs_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    demo_main()
    out = capsys.readouterr().out
    assert "input_required" in out
    assert "completed" in out
    assert '"side_effect_calls": 3' in out
