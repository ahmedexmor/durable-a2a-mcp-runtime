"""Offline runnable demo: working -> HITL input_required -> crash-safe resume -> completed."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .guards import RetryPolicy
from .mcp_registry import MCPToolRegistry
from .models import BudgetPolicy, StepSpec, ToolResult
from .runtime import DurableA2ARuntime


def build_demo_registry(side_effect_log: list[str]) -> MCPToolRegistry:
    """Register three deterministic enterprise DevOps MCP tools."""
    registry = MCPToolRegistry()

    def lookup_ticket(args: dict[str, Any], idempotency_key: str) -> ToolResult:
        side_effect_log.append(f"lookup_ticket:{idempotency_key}")
        return ToolResult(
            output={"ticket_id": args["ticket_id"], "severity": "sev2", "service": "payments-api"},
            tokens_used=420,
            cost_usd=0.0042,
        )

    def draft_patch(args: dict[str, Any], idempotency_key: str) -> ToolResult:
        side_effect_log.append(f"draft_patch:{idempotency_key}")
        return ToolResult(
            output={"service": args["service"], "patch_id": "PATCH-2027-041", "risk": "medium"},
            tokens_used=1180,
            cost_usd=0.0118,
        )

    def deploy_patch(args: dict[str, Any], idempotency_key: str) -> ToolResult:
        side_effect_log.append(f"deploy_patch:{idempotency_key}")
        return ToolResult(
            output={"patch_id": args["patch_id"], "status": "deployed", "canary_pct": 10},
            tokens_used=310,
            cost_usd=0.0031,
        )

    registry.register("lookup_ticket", lookup_ticket, description="Read incident ticket metadata")
    registry.register("draft_patch", draft_patch, description="Synthesize minimal remediation patch")
    registry.register(
        "deploy_patch",
        deploy_patch,
        description="Deploy canary patch (HITL gated)",
        side_effecting=True,
    )
    return registry


def main() -> None:
    """Run an end-to-end offline demonstration with simulated restart."""
    side_effect_log: list[str] = []
    registry = build_demo_registry(side_effect_log)
    steps = [
        StepSpec(
            step_id="step-1-lookup",
            tool_name="lookup_ticket",
            args={"ticket_id": "INC-8842"},
            idempotency_key="inc-8842:lookup",
            estimated_tokens=500,
            estimated_cost_usd=0.005,
        ),
        StepSpec(
            step_id="step-2-draft",
            tool_name="draft_patch",
            args={},
            args_builder=lambda out: {"service": out["step-1-lookup"]["service"]},
            idempotency_key="inc-8842:draft",
            estimated_tokens=1500,
            estimated_cost_usd=0.015,
        ),
        StepSpec(
            step_id="step-3-deploy",
            tool_name="deploy_patch",
            args={},
            args_builder=lambda out: {"patch_id": out["step-2-draft"]["patch_id"]},
            idempotency_key="inc-8842:deploy",
            estimated_tokens=400,
            estimated_cost_usd=0.004,
            requires_approval=True,
            approval_reason="Production canary deployment requires SRE sign-off",
        ),
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "runtime.db"
        audit_path = Path(tmpdir) / "audit.jsonl"

        rt1 = DurableA2ARuntime(
            db_path=db_path,
            audit_path=audit_path,
            registry=registry,
            budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=0.25, max_steps=10),
            retry_policy=RetryPolicy(max_retries=2, base_delay_s=0.0),
        )
        first = rt1.run_task("task-inc-8842", steps)
        print("Phase 1:", json.dumps({"status": first.status.value, "pending": first.pending_step}))
        rt1.close()

        # Simulate brand-new worker process reopening SQLite WAL checkpoint.
        rt2 = DurableA2ARuntime(
            db_path=db_path,
            audit_path=audit_path,
            registry=registry,
            budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=0.25, max_steps=10),
            retry_policy=RetryPolicy(max_retries=2, base_delay_s=0.0),
        )
        rt2.approve_step(
            "task-inc-8842",
            "step-3-deploy",
            reviewer="sre-oncall",
            note="Canary approved for 10% traffic",
        )
        final = rt2.run_task("task-inc-8842", steps)
        valid, count, msg = rt2.audit.verify_chain()
        print(
            "Phase 2:",
            json.dumps(
                {
                    "status": final.status.value,
                    "completed_steps": final.completed_steps,
                    "reused_checkpoints": final.reused_checkpoints,
                    "total_tokens": final.total_tokens,
                    "total_cost_usd": final.total_cost_usd,
                    "side_effect_calls": len(side_effect_log),
                    "audit_valid": valid,
                    "audit_events": count,
                    "audit_msg": msg,
                }
            ),
        )
        rt2.close()


if __name__ == "__main__":
    main()
