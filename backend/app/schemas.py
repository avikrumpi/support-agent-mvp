"""Request/response models. Kept in one file since the API surface is small
enough that splitting it further would just add navigation overhead."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class ChatMessageIn(BaseModel):
    conversation_id: Optional[str] = Field(
        default=None,
        description="Omit on the first message; the server will create one and return it.",
    )
    message: str = Field(min_length=1, max_length=4000)
    customer_email: Optional[str] = Field(
        default=None, description="Used to look up account/order context from the CRM."
    )


class Citation(BaseModel):
    source: str
    detail: str


class ExplainabilityTrace(BaseModel):
    """Everything a support lead would need to answer 'why did the bot say
    that?' without reading raw model output."""

    model_config = {"protected_namespaces": ()}

    trace_id: str
    intent: str
    intent_confidence: float
    detected_language: str
    crm_context_used: list[Citation] = Field(default_factory=list)
    escalation_triggered: bool
    escalation_reason: Optional[str] = None
    model_provider: str
    model_name: str
    latency_ms: int
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None


class ChatMessageOut(BaseModel):
    conversation_id: str
    reply: str
    escalated: bool
    ticket_id: Optional[str] = None
    trace: ExplainabilityTrace


class TranscriptionOut(BaseModel):
    text: str
    detected_language: str
    provider: str
    latency_ms: int


class TicketOut(BaseModel):
    ticket_id: str
    conversation_id: str
    status: str
    escalated: bool
    created_at: str
    messages: list[dict]
