"""Register grok-4.7 and grok-4.3 prices in Langfuse, which has no Grok prices by default.

Idempotent: a model that already has a definition in the project is left alone.
Run once per Langfuse project: `cd backend && uv run python -m app.grok.langfuse_prices`
"""

from __future__ import annotations

from langfuse import Langfuse
from langfuse.api.commons.types.model_usage_unit import ModelUsageUnit
from langfuse.api.commons.types.pricing_tier_input import PricingTierInput

from app.grok.client import PRICES


def main() -> None:
    langfuse = Langfuse()
    existing: set[str] = set()
    page = 1
    while True:  # Langfuse ships many built-in models, so read every page
        batch = langfuse.api.models.list(page=page, limit=100)
        existing |= {m.model_name for m in batch.data}
        if page >= batch.meta.total_pages:
            break
        page += 1
    for model, (p_in, p_cached, p_out) in PRICES.items():
        if model in existing:
            print(f"{model}: already defined")
            continue
        langfuse.api.models.create(
            model_name=model,
            match_pattern=f"(?i)^{model.replace('.', r'\.')}$",
            unit=ModelUsageUnit.TOKENS,
            pricing_tiers=[
                PricingTierInput(
                    name="Standard",
                    is_default=True,
                    priority=0,
                    conditions=[],
                    prices={
                        "input": p_in / 1e6,
                        "input_cached_tokens": p_cached / 1e6,
                        "output": p_out / 1e6,
                    },
                )
            ],
        )
        print(f"{model}: created (${p_in} / ${p_cached} cached / ${p_out} per 1M)")


if __name__ == "__main__":
    main()
