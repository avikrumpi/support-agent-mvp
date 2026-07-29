"""
Observability API for the "System & Data Flow" dashboard.

Two endpoints beyond the existing `/api/metrics/summary` (which stays as
the lightweight rolling-totals feed): a static description of the
multi-agent architecture (`/system-flow`), and per-turn agent trace detail
(`/traces`, `/traces/{trace_id}`) backed by the in-memory `TraceStore` in
app/tracing.py -- the actual per-agent latency/cost waterfall the flow page
renders.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.config import get_settings
from app.tracing import get_trace_store, langsmith_enabled

router = APIRouter(prefix="/api/observability", tags=["observability"])
settings = get_settings()

# Static description of the agent system/data flow. The flow page renders
# this graph and overlays it with live per-trace telemetry from
# /api/observability/traces/{trace_id}. Kept declarative (not inferred from
# spans) so the diagram stays stable even on a turn where a stage is
# skipped -- e.g. the response agent makes no LLM call on a hard escalation.
SYSTEM_FLOW_GRAPH = {
    "nodes": [
        {"id": "client", "label": "Client (chat / voice)", "type": "client"},
        {"id": "gateway", "label": "FastAPI Gateway", "type": "service"},
        {"id": "orchestrator", "label": "Orchestrator", "type": "orchestrator"},
        {"id": "intent_agent", "label": "Intent Agent", "type": "agent"},
        {"id": "crm_agent", "label": "CRM Grounding Agent", "type": "agent"},
        {"id": "escalation_agent", "label": "Escalation Agent", "type": "agent"},
        {"id": "response_agent", "label": "Response Agent", "type": "agent"},
        {"id": "mcp_server", "label": "MCP Tool Server", "type": "mcp"},
        {"id": "llm_provider", "label": "LLM Provider (Groq/OpenAI)", "type": "llm"},
        {"id": "ticket_store", "label": "Ticket Store", "type": "datastore"},
        {"id": "langsmith", "label": "LangSmith", "type": "observability"},
    ],
    "edges": [
        {"source": "client", "target": "gateway", "label": "send message"},
        {"source": "gateway", "target": "orchestrator", "label": "handle_turn()"},
        {"source": "orchestrator", "target": "intent_agent", "label": "1. classify intent"},
        {"source": "orchestrator", "target": "crm_agent", "label": "2. ground in CRM"},
        {"source": "orchestrator", "target": "escalation_agent", "label": "3. check policy"},
        {"source": "orchestrator", "target": "response_agent", "label": "4. draft reply"},
        {"source": "intent_agent", "target": "llm_provider", "label": "LLM call"},
        {"source": "response_agent", "target": "llm_provider", "label": "LLM call (skipped if hard-escalated)"},
        {"source": "crm_agent", "target": "mcp_server", "label": "get_crm_account / get_crm_order"},
        {"source": "escalation_agent", "target": "mcp_server", "label": "get_escalation_policy"},
        {"source": "orchestrator", "target": "ticket_store", "label": "persist turn"},
        {"source": "orchestrator", "target": "langsmith", "label": "trace spans"},
    ],
}


@router.get("/system-flow")
def get_system_flow() -> dict:
    return {**SYSTEM_FLOW_GRAPH, "langsmith_enabled": langsmith_enabled(), "llm_provider": settings.llm_provider}


@router.get("/traces")
def list_traces(limit: int = 20) -> dict:
    store = get_trace_store()
    trace_ids = store.list_traces(limit=limit)
    return {
        "traces": [{"trace_id": tid, **store.summary(tid)} for tid in trace_ids],
        "langsmith_enabled": langsmith_enabled(),
        "langsmith_project": settings.langsmith_project if langsmith_enabled() else None,
    }


@router.get("/traces/{trace_id}")
def get_trace(trace_id: str) -> dict:
    store = get_trace_store()
    spans = store.get_trace(trace_id)
    if not spans:
        raise HTTPException(status_code=404, detail="Trace not found (traces are in-memory and reset on restart)")
    return {"trace_id": trace_id, "summary": store.summary(trace_id), "spans": spans}
