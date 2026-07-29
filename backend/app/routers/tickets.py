from fastapi import APIRouter, HTTPException

from app.schemas import TicketOut
from app.services.ticket_service import ticket_service

router = APIRouter(prefix="/api/tickets", tags=["tickets"])


@router.get("/{conversation_id}", response_model=TicketOut)
def get_ticket(conversation_id: str) -> TicketOut:
    convo = ticket_service.get(conversation_id)
    if not convo:
        raise HTTPException(status_code=404, detail="conversation not found")

    return TicketOut(
        ticket_id=convo["ticket_id"],
        conversation_id=conversation_id,
        status=convo["status"],
        escalated=convo["escalated"],
        created_at=convo["created_at"],
        messages=convo["messages"],
    )
