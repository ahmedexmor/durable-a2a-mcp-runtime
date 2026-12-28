"""Offline example: Planner -> ToolAgent -> Verifier with Saga rollback & pricing ledger."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from durable_a2a import (
    BudgetPolicy,
    DurableA2ARuntime,
    MCPToolRegistry,
    ModelPricingLedger,
    MultiAgentA2AOrchestrator,
    SagaCoordinator,
    StepSpec,
    ToolResult,
)


def main() -> None:
    rolled_back: list[str] = []
    pricing = ModelPricingLedger()
    registry = MCPToolRegistry()

    def reserve_env(args: dict[str, Any], key: str) -> ToolResult:
        cost = pricing.record_usage("gemini-2.5-flash", input_tokens=600, output_tokens=150)
        return ToolResult(output={"env_id": "sbx-101", "service": args["service"]}, tokens_used=750, cost_usd=cost)

    def apply_patch(args: dict[str, Any], key: str) -> ToolResult:
        cost = pricing.record_usage("claude-sonnet-4", input_tokens=1200, output_tokens=400)
        return ToolResult(output={"patch_id": "P-2027-99", "canary_ok": False}, tokens_used=1600, cost_usd=cost)

    registry.register("reserve_env", reserve_env, side_effecting=True)
    registry.register("apply_patch", apply_patch, side_effecting=True)

    with tempfile.TemporaryDirectory() as tmp:
        rt = DurableA2ARuntime(
            db_path=Path(tmp) / "saga.db",
            audit_path=Path(tmp) / "saga.jsonl",
            registry=registry,
            budget=BudgetPolicy(max_tokens=10_000, max_cost_usd=0.25, max_steps=10),
        )
        saga = SagaCoordinator(audit=rt.audit)
        saga.register("step-1-env", lambda out: rolled_back.append(f"release:{out['env_id']}"))
        saga.register("step-2-patch", lambda out: rolled_back.append(f"revert:{out['patch_id']}"))

        orchestrator = MultiAgentA2AOrchestrator(
            rt,
            planner=lambda tid, goal: [
                StepSpec("step-1-env", "reserve_env", {"service": goal["service"]}, f"{tid}:env"),
                StepSpec("step-2-patch", "apply_patch", {"service": goal["service"]}, f"{tid}:patch"),
            ],
            verifier=lambda out: (
                bool(out.step_outputs["step-2-patch"].get("canary_ok")),
                "canary health check failed",
            ),
            saga=saga,
        )

        report = orchestrator.execute("task-saga-demo", {"service": "billing-api"})
        valid, events, _ = rt.audit.verify_chain()
        rt.close()

        print(
            json.dumps(
                {
                    "phase": report.phase,
                    "status": report.status.value,
                    "verified": report.verified,
                    "role_trace": report.role_trace,
                    "rolled_back_lifo": rolled_back,
                    "pricing_summary": pricing.summary(),
                    "audit_valid": valid,
                    "audit_events": events,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
