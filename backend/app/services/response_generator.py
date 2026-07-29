"""
Drafts the customer-facing reply and decides whether the ticket should be
escalated to a human.

Escalation logic is intentionally simple and intentionally *not* buried
inside the LLM prompt: a keyword check runs first (cheap, deterministic,
auditable), then a confidence-threshold check on the intent classification.
Anything a support lead needs to justify to a customer ("why did a bot
handle this?") should be traceable to one of these two checks, not to
opaque model behaviour.
"""
from dataclasses import dataclass, field

from app.config import get_settings
from app.services.crm_service import crm_service
from app.services.intent_classifier import IntentResult
from app.services.llm_provider import chat_completion

settings = get_settings()

_HARD_KEYWORDS = [k.strip().lower() for k in settings.hard_escalation_keywords.split(",") if k.strip()]

_SYSTEM_PROMPT_TEMPLATE = """You are a customer support agent for an online electronics retailer.
Tone: warm, concise, professional. Never invent order or account details --
only use the CRM CONTEXT provided below. If it doesn't answer the question,
say so plainly and offer to escalate.

Reply in the same language as the customer's message (detected language: {language}).

CRM CONTEXT:
{crm_context}
"""


@dataclass
class GeneratedResponse:
    reply: str
    escalated: bool
    escalation_reason: str | None
    crm_citations: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def _check_hard_escalation(message: str) -> str | None:
    lowered = message.lower()
    for keyword in _HARD_KEYWORDS:
        if keyword and keyword in lowered:
            return f"message contains escalation keyword: '{keyword}'"
    return None


def _build_crm_context(customer_email: str | None, order_id: str | None) -> tuple[str, list[dict]]:
    account = crm_service.get_account(customer_email)
    if not account:
        return "No account on file for this email.", []

    citations = [{"source": "crm.account", "detail": f"{account['name']} ({account['plan']} plan)"}]
    lines = [f"Customer: {account['name']} -- {account['plan']} plan, member since {account['member_since']}."]

    if order_id:
        order = crm_service.get_order(customer_email, order_id)
        if order:
            lines.append(
                f"Order {order['order_id']}: {order['item']}, status={order['status']}, eta={order['eta']}."
            )
            citations.append({"source": "crm.order", "detail": f"{order['order_id']} ({order['status']})"})
        else:
            lines.append(f"No order found matching '{order_id}' on this account.")
    else:
        lines.append(
            "Recent orders: "
            + "; ".join(f"{o['order_id']} ({o['status']})" for o in account["orders"])
        )
        citations.append({"source": "crm.orders", "detail": "recent order list"})

    return "\n".join(lines), citations


async def generate_response(
    message: str,
    intent_result: IntentResult,
    customer_email: str | None,
) -> GeneratedResponse:
    hard_reason = _check_hard_escalation(message)
    low_confidence = intent_result.confidence < settings.escalation_confidence_threshold
    escalated = bool(hard_reason) or low_confidence

    escalation_reason = None
    if hard_reason:
        escalation_reason = hard_reason
    elif low_confidence:
        escalation_reason = (
            f"intent confidence {intent_result.confidence:.2f} below threshold "
            f"{settings.escalation_confidence_threshold:.2f}"
        )

    crm_context, citations = _build_crm_context(customer_email, intent_result.order_id)

    if escalated and hard_reason:
        # Don't let the model free-write on legally/emotionally sensitive
        # topics -- hand off with a fixed, reviewed message instead.
        reply = (
            "Thanks for letting me know -- this needs a closer look from our team, "
            "so I'm connecting you with a support specialist right now. They'll "
            "follow up shortly with next steps."
        )
        return GeneratedResponse(
            reply=reply, escalated=True, escalation_reason=escalation_reason,
            crm_citations=citations, provider="n/a (fixed handoff message)", model="n/a",
        )

    from app.services.language_service import detect_language
    language = detect_language(message)

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(language=language, crm_context=crm_context)
    result = await chat_completion(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": message},
        ],
        temperature=0.3,
    )

    if escalated:
        result.content += (
            "\n\nI'm also looping in a specialist on our team to double-check this "
            "for you, just to be safe."
        )

    return GeneratedResponse(
        reply=result.content,
        escalated=escalated,
        escalation_reason=escalation_reason,
        crm_citations=citations,
        provider=result.provider,
        model=result.model,
        latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
    )
