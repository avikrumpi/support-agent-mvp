"""
In-memory ticket + conversation store.

This is the one part of the MVP that is explicitly NOT production-shaped:
it's a process-local dict, so it doesn't survive a restart and doesn't work
across multiple replicas. That trade-off is called out loudly in
docs/ARCHITECTURE.md's "Known limitations" section -- swapping this for
Postgres or Redis is a bounded, well-isolated piece of follow-up work
because every other service already talks to `TicketService`, never to a
dict directly.
"""
import uuid
from datetime import datetime, timezone
from threading import Lock

from app.config import get_settings

settings = get_settings()


class TicketService:
    def __init__(self) -> None:
        self._conversations: dict[str, dict] = {}
        self._lock = Lock()

    def get_or_create_conversation(self, conversation_id: str | None) -> str:
        with self._lock:
            if conversation_id and conversation_id in self._conversations:
                return conversation_id
            new_id = conversation_id or f"conv_{uuid.uuid4().hex[:12]}"
            self._conversations[new_id] = {
                "ticket_id": f"tkt_{uuid.uuid4().hex[:10]}",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "status": "open",
                "escalated": False,
                "messages": [],
            }
            return new_id

    def append_turn(self, conversation_id: str, role: str, content: str, trace: dict | None = None) -> None:
        with self._lock:
            convo = self._conversations[conversation_id]
            convo["messages"].append({"role": role, "content": content, "trace": trace})
            convo["messages"] = convo["messages"][-settings.max_conversation_turns_stored:]

    def mark_escalated(self, conversation_id: str, reason: str) -> None:
        with self._lock:
            convo = self._conversations[conversation_id]
            convo["escalated"] = True
            convo["status"] = "escalated"
            convo["escalation_reason"] = reason

    def get(self, conversation_id: str) -> dict | None:
        return self._conversations.get(conversation_id)

    def get_ticket_id(self, conversation_id: str) -> str | None:
        convo = self._conversations.get(conversation_id)
        return convo["ticket_id"] if convo else None


ticket_service = TicketService()
