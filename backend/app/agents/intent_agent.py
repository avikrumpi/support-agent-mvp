"""
Intent Classification Agent.

We deliberately classify intent as a separate, small LLM call rather than
folding it into the same prompt that drafts the reply. Two reasons:

1. Explainability -- the /chat endpoint needs to report *why* a ticket was
   or wasn't escalated, independent of the reply text itself. That's much
   easier to audit if intent + confidence are their own structured object
   instead of something we'd have to parse back out of a conversational
   response.
2. It lets us route *before* generating an expensive reply -- e.g. a
   billing dispute could in principle skip generation entirely and go
   straight to a human. That branch isn't wired up in this MVP, but the
   separation is what makes it a small change later instead of a rewrite.

This is the first stage the orchestrator (app/agents/orchestrator.py) runs
on every turn. Its LLM call is traced as `llm_call:intent_agent`, distinct
from the response agent's `llm_call:response_agent` -- see the latency
waterfall on the flow page.
"""
import json
from dataclasses import dataclass

from app.services.llm_provider import chat_completion
from app.tracing import get_tracer

VALID_INTENTS = (
    "order_status",
    "billing",
    "technical_issue",
    "complaint",
    "escalation_request",
    "general_inquiry",
)

_SYSTEM_PROMPT = f"""You are an intent classifier for a customer support system.
Classify the customer's message into exactly one of these intents:
{", ".join(VALID_INTENTS)}

Respond with ONLY a JSON object, no prose, in this exact shape:
{{
  "intent": "<one of the intents above>",
  "confidence": <float between 0 and 1>,
  "entities": {{"order_id": "<string or null>"}},
  "reasoning": "<one short sentence explaining the classification>"
}}
"""


@dataclass
class IntentResult:
    intent: str
    confidence: float
    order_id: str | None
    reasoning: str
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float = 0.0


async def classify_intent(message: str) -> IntentResult:
    tracer = get_tracer()
    with tracer.span(
        name="llm_call:intent_agent",
        run_type="llm",
        inputs={"message_length": len(message)},
        metadata={"agent": "intent_agent"},
    ) as span:
        result = await chat_completion(
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": message},
            ],
            temperature=0.0,
            json_mode=True,
            agent_name="intent_agent",
        )
        span.set_outputs({
            "provider": result.provider, "model": result.model, "latency_ms": result.latency_ms,
            "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
            "cost_usd": result.cost_usd,
        })

    telemetry = dict(
        provider=result.provider, model=result.model, latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens, completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
    )
    try:
        parsed = json.loads(result.content)
        intent = parsed.get("intent", "general_inquiry")
        if intent not in VALID_INTENTS:
            intent = "general_inquiry"
        return IntentResult(
            intent=intent,
            confidence=float(parsed.get("confidence", 0.5)),
            order_id=(parsed.get("entities") or {}).get("order_id"),
            reasoning=parsed.get("reasoning", ""),
            **telemetry,
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        # Model returned something we couldn't parse -- fail safe rather
        # than crash the request. Low confidence here means the escalation
        # agent's confidence check will route this to a human.
        return IntentResult(intent="general_inquiry", confidence=0.0, order_id=None,
                             reasoning="classifier_parse_failure", **telemetry)
