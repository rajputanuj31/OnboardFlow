"""Model prices (USD per million tokens), for per-message cost tracking.

Source: developers.openai.com/api/docs/pricing, standard tier, checked 2026-11-25. Cached
input tokens are recorded separately but costed at the full input price, so reported costs
are an upper bound rather than an optimistic guess.
"""

from __future__ import annotations

PRICES: dict[str, tuple[float, float]] = {
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "text-embedding-3-small": (0.02, 0.0),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICES.get(model, (0.0, 0.0))
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


def is_priced(model: str) -> bool:
    return model in PRICES
