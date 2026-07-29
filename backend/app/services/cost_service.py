"""
Cost estimation.

Groq and OpenAI both bill per input/output token but at very different
rates, and those rates change often enough that hard-coding "the" price is
guaranteed to go stale. Rather than pretend this is exact, we keep a small,
clearly-labelled lookup table with a fallback rate, and treat every number
this module produces as an *estimate for dashboard purposes only* -- real
billing reconciliation should come from the provider's own usage export,
which we say explicitly in docs/RUNBOOK.md.

Prices are USD per 1,000 tokens, checked against public pricing pages as of
mid-2026. Update PRICING when your provider changes rates.
"""
from dataclasses import dataclass

PRICING: dict[str, dict[str, float]] = {
    # provider:model -> {"in": $/1k prompt tokens, "out": $/1k completion tokens}
    "groq:llama-3.3-70b-versatile": {"in": 0.00059, "out": 0.00079},
    "openai:gpt-4o-mini": {"in": 0.00015, "out": 0.00060},
}

_FALLBACK_RATE = {"in": 0.0005, "out": 0.0015}


@dataclass
class CostEstimate:
    usd: float
    rate_source: str  # "known" or "fallback" -- surfaced in the UI so nobody
                        # mistakes a guess for a real invoice number.


def estimate_cost(provider: str, model: str, prompt_tokens: int | None,
                    completion_tokens: int | None) -> CostEstimate:
    if not prompt_tokens and not completion_tokens:
        return CostEstimate(usd=0.0, rate_source="known")

    key = f"{provider}:{model}"
    rates = PRICING.get(key)
    source = "known"
    if rates is None:
        rates = _FALLBACK_RATE
        source = "fallback"

    usd = ((prompt_tokens or 0) / 1000) * rates["in"] + ((completion_tokens or 0) / 1000) * rates["out"]
    return CostEstimate(usd=round(usd, 6), rate_source=source)
