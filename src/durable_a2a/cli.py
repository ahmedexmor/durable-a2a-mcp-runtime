"""Unified CLI: inspect, approve, replay, verify-audit, and chaos-bench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .audit import AuditTrail
from .store import CheckpointStore


def _cmd_inspect(args: argparse.Namespace) -> int:
    store = CheckpointStore(Path(args.db))
    try:
        task = store.get_task(args.task_id)
        completed = store.list_completed_steps(args.task_id)
        payload = {
            "task_id": task["task_id"],
            "status": task["status"],
            "total_tokens": task["total_tokens"],
            "total_cost_usd": round(float(task["total_cost_usd"]), 6),
            "completed_steps": [s["step_id"] for s in completed],
            "error": task["error"],
        }
        print(json.dumps(payload, indent=2))
        return 0
    finally:
        store.close()


def _cmd_approve(args: argparse.Namespace) -> int:
    from .models import ApprovalStatus

    store = CheckpointStore(Path(args.db))
    audit = AuditTrail(Path(args.audit))
    try:
        store.resolve_approval(
            args.task_id,
            args.step_id,
            ApprovalStatus.APPROVED,
            reviewer=args.reviewer,
            note=args.note,
        )
        audit.append(
            task_id=args.task_id,
            event_type="hitl_approved",
            step_id=args.step_id,
            payload={"reviewer": args.reviewer, "note": args.note},
        )
        print(
            json.dumps(
                {
                    "task_id": args.task_id,
                    "step_id": args.step_id,
                    "decision": "approved",
                    "reviewer": args.reviewer,
                },
                indent=2,
            )
        )
        return 0
    finally:
        store.close()


def _cmd_replay(args: argparse.Namespace) -> int:
    store = CheckpointStore(Path(args.db))
    try:
        steps = store.list_completed_steps(args.task_id)
        replay_log = [
            {
                "step_id": s["step_id"],
                "tool_name": s["tool_name"],
                "idempotency_key": s["idempotency_key"],
                "tokens_used": s["tokens_used"],
                "cost_usd": round(float(s["cost_usd"]), 6),
                "output": s["output"],
            }
            for s in steps
        ]
        print(json.dumps({"task_id": args.task_id, "steps": replay_log}, indent=2))
        return 0
    finally:
        store.close()


def _cmd_verify_audit(args: argparse.Namespace) -> int:
    trail = AuditTrail(Path(args.audit))
    valid, count, message = trail.verify_chain()
    print(json.dumps({"valid": valid, "events_checked": count, "message": message}, indent=2))
    return 0 if valid else 1


def _cmd_chaos_bench(args: argparse.Namespace) -> int:
    repo_bench = Path(__file__).resolve().parent.parent.parent / "benchmarks" / "chaos_sweep.py"
    if not repo_bench.exists():
        print(json.dumps({"error": f"benchmark script not found at {repo_bench}"}), file=sys.stderr)
        return 2
    import importlib.util

    spec = importlib.util.spec_from_file_location("chaos_sweep", repo_bench)
    if spec is None or spec.loader is None:
        return 2
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.run_sweep(runs_per_rate=args.runs)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="durable-a2a",
        description="CLI for durable-a2a-mcp-runtime checkpoints, HITL approvals, audit trails, and chaos benchmarks.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect durable task state and budget totals")
    p_ins.add_argument("--db", required=True)
    p_ins.add_argument("--task-id", required=True)
    p_ins.set_defaults(func=_cmd_inspect)

    p_app = sub.add_parser("approve", help="Approve a paused HITL step")
    p_app.add_argument("--db", required=True)
    p_app.add_argument("--audit", required=True)
    p_app.add_argument("--task-id", required=True)
    p_app.add_argument("--step-id", required=True)
    p_app.add_argument("--reviewer", required=True)
    p_app.add_argument("--note", default="")
    p_app.set_defaults(func=_cmd_approve)

    p_rep = sub.add_parser("replay", help="Print checkpointed step outputs without re-running tools")
    p_rep.add_argument("--db", required=True)
    p_rep.add_argument("--task-id", required=True)
    p_rep.set_defaults(func=_cmd_replay)

    p_ver = sub.add_parser("verify-audit", help="Verify SHA-256 hash-chained JSONL audit integrity")
    p_ver.add_argument("--audit", required=True)
    p_ver.set_defaults(func=_cmd_verify_audit)

    p_ch = sub.add_parser("chaos-bench", help="Run chaos crash-rate sweep benchmark (0/25/50/75%%)")
    p_ch.add_argument("--runs", type=int, default=40)
    p_ch.set_defaults(func=_cmd_chaos_bench)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
