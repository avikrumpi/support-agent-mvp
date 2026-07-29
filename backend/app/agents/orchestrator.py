"""
Support Agent Orchestrator.

Coordinates the four agents that handle one chat turn, in order:

  1. IntentAgent        -- classify_intent()      (LLM call)
  2. CRM Grounding Agent -- crm_agent.build_context()  (MCP tool calls)
  3. Escalation Agent     -- escalation_agent.evaluate() (MCP tool call)
  4. Response Agent        -- response_agent.draft_reply() (LLM call, or
                              skipped in favor of a fixed message on a hard
                              escalation)

Each stage runs inside its own trace span (see app/tracing.py), nested
under one parent trace per turn, so the observability page can render the
full waterfall: which stage was slow, how much each LLM call cost, and
when an MCP tool was consulted versus when the model reasoned on its own.

This is the single call site app/routers/chat.py uses -- it used to call
`classify_intent()` and `generate_response()` directly and inline the
escalation-marking logic; that's now all here, in one place, matching how
the actual request is shaped: one orchestrator, four specialized agents,
not two ad hoc LLM calls with logic threaded between them.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.agents import crm_agent, escalation_agent, response_agent
from app.agents.intent_agent import IntentResult, classify_intent
from app.services.language_service import detect_language
from app.tracing import get_tracer


@dataclass
class TurnResult:
    trace_id: str
    reply: str
    escalated: bool
    escalation_reason: str | None
    intent: IntentResult
    detected_language: str
    crm_citations: list[dict]
    model_provider: str
    model_name: str
    total_latency_ms: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: float
    stage_telemetry: list[dict[str, Any]] = field(default_factory=list)


def _stage(name: str, start_perf: float, **fields) -> dict[str, Any]:
    return {"stage": name, "wall_latency_ms": round((time.perf_counter() - start_perf) * 1000, 1), **fields}


async def handle_turn(message: str, customer_email: str | None) -> TurnResult:
    tracer = get_tracer()
    trace_id = tracer.start_new_trace()
    stage_telemetry: list[dict[str, Any]] = []

    with tracer.span(
        name="orchestrator:support_turn",
        run_type="chain",
        inputs={"message_length": len(message), "has_customer_email": bool(customer_email)},
        metadata={"pipeline": "support_agent_v1"},
    ):
        # Stage 0 -- language detection (fast, local, no LLM call)
        language = detect_language(message)

        # Stage 1 -- intent classification (LLM call)
        t0 = time.perf_counter()
        intent_result = await classify_intent(message)
        stage_telemetry.append(_stage(
            "intent_agent", t0, provider=intent_result.provider, model=intent_result.model,
            cost_usd=intent_result.cost_usd, prompt_tokens=intent_result.prompt_tokens,
            completion_tokens=intent_result.completion_tokens,
            reasoning=f"Classified as '{intent_result.intent}' (confidence {intent_result.confidence:.2f}): "
                      f"{intent_result.reasoning}",
        ))

        # Stage 2 -- CRM grounding (MCP tool calls)
        t0 = time.perf_counter()
        crm_context = await crm_agent.build_context(customer_email, intent_result.order_id)
        stage_telemetry.append(_stage(
            "crm_grounding_agent", t0, cost_usd=0.0,
            reasoning=f"{'Found account, ' if crm_context.account_found else 'No account found, '}"
                      f"{len(crm_context.citations)} citation(s) via MCP.",
        ))

        # Stage 3 -- escalation policy (MCP tool call + deterministic checks)
        t0 = time.perf_counter()
        escalation = await escalation_agent.evaluate(message, intent_result.confidence)
        stage_telemetry.append(_stage(
            "escalation_agent", t0, cost_usd=0.0,
            reasoning=escalation.reason or "No escalation trigger matched.",
        ))

        # Stage 4 -- response drafting (LLM call, or fixed message if hard-escalated)
        t0 = time.perf_counter()
        drafted = await response_agent.draft_reply(message, language, crm_context, escalation)
        stage_telemetry.append(_stage(
            "response_agent", t0, provider=drafted.provider, model=drafted.model,
            cost_usd=drafted.cost_usd, prompt_tokens=drafted.prompt_tokens,
            completion_tokens=drafted.completion_tokens,
            reasoning="Drafted via LLM." if drafted.generated_by_llm else "Fixed handoff message (no LLM call).",
        ))

    total_latency_ms = sum(s["wall_latency_ms"] for s in stage_telemetry)
    total_prompt_tokens = (intent_result.prompt_tokens or 0) + (drafted.prompt_tokens or 0)
    total_completion_tokens = (intent_result.completion_tokens or 0) + (drafted.completion_tokens or 0)
    total_cost_usd = intent_result.cost_usd + drafted.cost_usd

    return TurnResult(
        trace_id=trace_id,
        reply=drafted.reply,
        escalated=escalation.escalated,
        escalation_reason=escalation.reason,
        intent=intent_result,
        detected_language=language,
        crm_citations=crm_context.citations,
        model_provider=drafted.provider or intent_result.provider,
        model_name=drafted.model or intent_result.model,
        total_latency_ms=round(total_latency_ms),
        total_prompt_tokens=total_prompt_tokens,
        total_completion_tokens=total_completion_tokens,
        total_cost_usd=round(total_cost_usd, 6),
        stage_telemetry=stage_telemetry,
    )
