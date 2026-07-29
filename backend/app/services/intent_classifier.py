"""
Intent classification.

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
"""
import json
from dataclasses import dataclass

from app.services.llm_provider import chat_completion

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


async def classify_intent(message: str) -> IntentResult:
    result = await chat_completion(
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": message},
        ],
        temperature=0.0,
        json_mode=True,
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
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        # Model returned something we couldn't parse -- fail safe rather
        # than crash the request. Low confidence here means the response
        # generator's escalation check will route this to a human.
        return IntentResult(intent="general_inquiry", confidence=0.0, order_id=None,
                             reasoning="classifier_parse_failure")
