from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.config import get_settings
from app.tracing import langsmith_enabled
from app.services.metrics_aggregator import metrics_aggregator

router = APIRouter(tags=["metrics"])
settings = get_settings()


@router.get("/metrics")
def prometheus_metrics() -> Response:
    """Standard Prometheus scrape target. Point your existing Grafana /
    Prometheus stack at this in a real deployment; the JSON summary below is
    for the bundled demo dashboard only."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.get("/api/metrics/summary")
def metrics_summary() -> dict:
    """Feeds the React flow/dashboard page: recent turns, running totals,
    and a plain-language security posture block. Nothing here is a secret --
    it's status information, safe to expose to an internal ops UI."""
    summary = metrics_aggregator.summary()
    summary["security"] = {
        "api_keys": "Loaded server-side from environment variables; never sent to the browser or logged.",
        "pii_in_logs": "Customer email is used for CRM lookups only; logs and traces store conversation "
                       "IDs, not raw email addresses or message content.",
        "transport": "Container listens on plain HTTP; terminate TLS at your ingress/load balancer "
                     "in any non-local deployment (see docs/RUNBOOK.md).",
        "data_retention": "Conversations and tickets are in-memory only and cleared on restart in this MVP.",
        "tool_boundary": "CRM records and the escalation policy are only reachable through MCP tools "
                         "(app/mcp/server.py) -- agents never touch the mock CRM file or read escalation "
                         "settings directly, which is what lets either be swapped for a real, "
                         "governed service without an agent code change.",
        "prompt_injection_note": "CRM context is inserted as data, not instructions, and the system "
                                 "prompt forbids inventing account details -- reduces but does not "
                                 "eliminate injection risk from customer-supplied text.",
    }
    summary["observability"] = {
        "prometheus": True,
        "langsmith_tracing": langsmith_enabled(),
        "langsmith_project": settings.langsmith_project if langsmith_enabled() else None,
        "mcp_tools": ["get_crm_account", "get_crm_order", "get_escalation_policy"],
        "per_agent_tracing": "Every LLM and MCP tool call is captured as its own span (see "
                             "/api/observability/traces) with latency, tokens, and cost -- "
                             "not just an aggregate per-turn number.",
    }
    summary["active_provider"] = settings.llm_provider
    return summary
