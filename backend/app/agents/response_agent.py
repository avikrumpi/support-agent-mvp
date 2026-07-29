"""
Response Drafting Agent.

Takes the outputs of the upstream agents -- CRM grounding
(app/agents/crm_agent.py) and the escalation decision
(app/agents/escalation_agent.py) -- and either drafts a grounded reply via
the LLM, or returns a fixed, reviewed handoff message without calling the
model at all when a hard escalation keyword was matched. That branch
matters for the same reason the escalation agent runs before this one:
legally/emotionally sensitive topics shouldn't be free-written by the
model, no matter how the prompt is worded.

This agent no longer does its own CRM lookups or escalation checks (that
used to all live in one function, `generate_response`) -- splitting those
into their own agents is what makes each step separately traceable on the
observability page and separately testable in isolation.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.crm_agent import CRMContext
from app.agents.escalation_agent import EscalationDecision
from app.services.llm_provider import chat_completion
from app.tracing import get_tracer

_SYSTEM_PROMPT_TEMPLATE = """You are a customer support agent for an online electronics retailer.
Tone: warm, concise, professional. Never invent order or account details --
only use the CRM CONTEXT provided below. If it doesn't answer the question,
say so plainly and offer to escalate.

Reply in the same language as the customer's message (detected language: {language}).

CRM CONTEXT:
{crm_context}
"""

_FIXED_HANDOFF_MESSAGE = (
    "Thanks for letting me know -- this needs a closer look from our team, "
    "so I'm connecting you with a support specialist right now. They'll "
    "follow up shortly with next steps."
)


@dataclass
class DraftedReply:
    reply: str
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float = 0.0
    generated_by_llm: bool = True


async def draft_reply(
    message: str,
    language: str,
    crm_context: CRMContext,
    escalation: EscalationDecision,
) -> DraftedReply:
    if escalation.hard_triggered:
        # Don't let the model free-write on legally/emotionally sensitive
        # topics -- hand off with a fixed, reviewed message instead. No LLM
        # call is made at all, which also means no cost/latency for this
        # stage -- visible as a skipped span on the flow page.
        return DraftedReply(reply=_FIXED_HANDOFF_MESSAGE, provider="n/a (fixed handoff)", model="n/a",
                             generated_by_llm=False)

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(language=language, crm_context=crm_context.context_text)

    tracer = get_tracer()
    with tracer.span(
        name="llm_call:response_agent",
        run_type="llm",
        inputs={"message_length": len(message), "language": language},
        metadata={"agent": "response_agent"},
    ) as span:
        result = await chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": message},
            ],
            temperature=0.3,
            agent_name="response_agent",
        )
        span.set_outputs({
            "provider": result.provider, "model": result.model, "latency_ms": result.latency_ms,
            "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens,
            "cost_usd": result.cost_usd,
        })

    reply = result.content
    if escalation.escalated:
        reply += (
            "\n\nI'm also looping in a specialist on our team to double-check this "
            "for you, just to be safe."
        )

    return DraftedReply(
        reply=reply,
        provider=result.provider,
        model=result.model,
        latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
    )
