"""Per-model token pricing ledger for FinOps cost estimation and hard USD caps."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelRate:
    """USD pricing per 1,000,000 input and output tokens."""

    model_id: str
    input_usd_per_1m: float
    output_usd_per_1m: float


DEFAULT_RATES: dict[str, ModelRate] = {
    "gpt-4o": ModelRate("gpt-4o", 2.50, 10.00),
    "gpt-4o-mini": ModelRate("gpt-4o-mini", 0.15, 0.60),
    "claude-sonnet-4": ModelRate("claude-sonnet-4", 3.00, 15.00),
    "gemini-2.5-flash": ModelRate("gemini-2.5-flash", 0.30, 2.50),
    "gemini-2.5-pro": ModelRate("gemini-2.5-pro", 1.25, 10.00),
    "local-vllm": ModelRate("local-vllm", 0.00, 0.00),
}


class ModelPricingLedger:
    """Calculates exact USD cost for agent LLM calls and tracks spend by model."""

    def __init__(self, rates: dict[str, ModelRate] | None = None) -> None:
        self._rates: dict[str, ModelRate] = dict(DEFAULT_RATES)
        if rates:
            self._rates.update(rates)
        self._totals: dict[str, dict[str, float]] = {}

    def register_rate(
        self,
        model_id: str,
        *,
        input_usd_per_1m: float,
        output_usd_per_1m: float,
    ) -> None:
        """Register or override pricing for a model identifier."""
        if input_usd_per_1m < 0.0 or output_usd_per_1m < 0.0:
            raise ValueError("token rates must be non-negative")
        self._rates[model_id] = ModelRate(
            model_id=model_id,
            input_usd_per_1m=input_usd_per_1m,
            output_usd_per_1m=output_usd_per_1m,
        )

    def estimate_cost_usd(
        self,
        model_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
    ) -> float:
        """Compute exact USD cost for a token usage tuple."""
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("token counts must be non-negative")
        if model_id not in self._rates:
            raise KeyError(f"Unknown model_id '{model_id}'. Known: {sorted(self._rates)}")
        rate = self._rates[model_id]
        cost = (
            (input_tokens / 1_000_000.0) * rate.input_usd_per_1m
            + (output_tokens / 1_000_000.0) * rate.output_usd_per_1m
        )
        return round(cost, 8)

    def record_usage(
        self,
        model_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
    ) -> float:
        """Record actual token usage and return its calculated USD cost."""
        cost = self.estimate_cost_usd(
            model_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        bucket = self._totals.setdefault(
            model_id,
            {"input_tokens": 0.0, "output_tokens": 0.0, "cost_usd": 0.0, "calls": 0.0},
        )
        bucket["input_tokens"] += float(input_tokens)
        bucket["output_tokens"] += float(output_tokens)
        bucket["cost_usd"] = round(bucket["cost_usd"] + cost, 8)
        bucket["calls"] += 1.0
        return cost

    def summary(self) -> dict[str, object]:
        """Return aggregate spend breakdown across all recorded models."""
        total_cost = round(sum(v["cost_usd"] for v in self._totals.values()), 8)
        total_input = int(sum(v["input_tokens"] for v in self._totals.values()))
        total_output = int(sum(v["output_tokens"] for v in self._totals.values()))
        return {
            "total_input_tokens": total_input,
            "total_output_tokens": total_output,
            "total_cost_usd": total_cost,
            "by_model": dict(self._totals),
        }
