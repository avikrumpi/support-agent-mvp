import time

from fastapi import APIRouter

from app.agents.orchestrator import handle_turn
from app.observability import CHAT_LATENCY, CHAT_REQUESTS, logger, new_request_id, timed
from app.schemas import ChatMessageIn, ChatMessageOut, Citation, ExplainabilityTrace
from app.services.metrics_aggregator import TurnRecord, metrics_aggregator, now_iso
from app.services.ticket_service import ticket_service

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("", response_model=ChatMessageOut)
async def send_message(payload: ChatMessageIn) -> ChatMessageOut:
    request_id = new_request_id()
    turn_start = time.perf_counter()

    conversation_id = ticket_service.get_or_create_conversation(payload.conversation_id)
    ticket_service.append_turn(conversation_id, "user", payload.message)

    with timed(CHAT_LATENCY):
        turn = await handle_turn(payload.message, payload.customer_email)

    if turn.escalated:
        ticket_service.mark_escalated(conversation_id, turn.escalation_reason or "unspecified")

    total_latency_ms = int((time.perf_counter() - turn_start) * 1000)

    trace = ExplainabilityTrace(
        trace_id=turn.trace_id,
        intent=turn.intent.intent,
        intent_confidence=round(turn.intent.confidence, 3),
        detected_language=turn.detected_language,
        crm_context_used=[Citation(**c) for c in turn.crm_citations],
        escalation_triggered=turn.escalated,
        escalation_reason=turn.escalation_reason,
        model_provider=turn.model_provider,
        model_name=turn.model_name,
        latency_ms=total_latency_ms,
        prompt_tokens=turn.total_prompt_tokens,
        completion_tokens=turn.total_completion_tokens,
    )

    ticket_service.append_turn(conversation_id, "assistant", turn.reply, trace.model_dump())

    metrics_aggregator.record(TurnRecord(
        timestamp=now_iso(),
        conversation_id=conversation_id,
        trace_id=turn.trace_id,
        intent=turn.intent.intent,
        confidence=round(turn.intent.confidence, 3),
        provider=turn.model_provider,
        model=turn.model_name,
        prompt_tokens=turn.total_prompt_tokens,
        completion_tokens=turn.total_completion_tokens,
        cost_usd=turn.total_cost_usd,
        latency_ms=total_latency_ms,
        escalated=turn.escalated,
        escalation_reason=turn.escalation_reason,
    ))

    CHAT_REQUESTS.labels(intent=turn.intent.intent, escalated=str(turn.escalated)).inc()
    logger.info(
        "chat_turn_completed",
        extra={
            "request_id": request_id,
            "conversation_id": conversation_id,
            "trace_id": turn.trace_id,
            "intent": turn.intent.intent,
            "confidence": turn.intent.confidence,
            "escalated": turn.escalated,
            "latency_ms": total_latency_ms,
            "cost_usd": turn.total_cost_usd,
            "provider": turn.model_provider,
        },
    )

    return ChatMessageOut(
        conversation_id=conversation_id,
        reply=turn.reply,
        escalated=turn.escalated,
        ticket_id=ticket_service.get_ticket_id(conversation_id) if turn.escalated else None,
        trace=trace,
    )
