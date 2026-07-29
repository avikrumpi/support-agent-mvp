"""
MCP (Model Context Protocol) server for the support agent.

Why this exists: the CRM and the escalation policy are the kind of governed,
shared resources that in a real deployment would be owned by other teams
(Support Ops, RevOps) and exposed to *any* MCP-speaking client -- not just
this app's agents. Putting them behind an MCP server keeps that boundary
honest even in a demo: agents never import `crm_service` or read
`settings.hard_escalation_keywords` directly, they call a tool over the
protocol. That's what lets you swap the mock CRM for a real Salesforce/
Zendesk MCP server, or move the escalation policy to a Support Ops-owned
policy service, later -- with a change to this one file, not to any agent.

Tools exposed:
  - get_crm_account(email)            -> account profile + order list
  - get_crm_order(email, order_id)     -> a single order's status/eta
  - get_escalation_policy()             -> hard keywords + confidence threshold
"""
from __future__ import annotations

import json

from mcp.server.fastmcp import FastMCP

from app.config import get_settings
from app.services.crm_service import crm_service

mcp = FastMCP("support-agent-tools")
settings = get_settings()


@mcp.tool()
def get_crm_account(email: str) -> str:
    """Look up a customer's CRM account by email: name, plan tier, member
    since date, and their recent orders. Returns {"found": false} if there's
    no account on file for this email (e.g. a guest / unknown customer).
    """
    account = crm_service.get_account(email)
    if not account:
        return json.dumps({"found": False, "email": email})
    return json.dumps({"found": True, "email": email, **account})


@mcp.tool()
def get_crm_order(email: str, order_id: str) -> str:
    """Look up a single order (item, status, ETA) for a customer's account
    by order ID. Returns {"found": false} if the order doesn't exist on
    this account.
    """
    order = crm_service.get_order(email, order_id)
    if not order:
        return json.dumps({"found": False, "email": email, "order_id": order_id})
    return json.dumps({"found": True, **order})


@mcp.tool()
def get_escalation_policy() -> str:
    """Return the current escalation policy: the hard keyword list that
    always triggers a human handoff regardless of model confidence, and the
    minimum intent-classification confidence below which a ticket also
    escalates. Fetched live (not hardcoded in agent code) so the policy can
    be owned and versioned by a Support Ops team independently of the agent
    codebase.
    """
    keywords = [k.strip() for k in settings.hard_escalation_keywords.split(",") if k.strip()]
    return json.dumps({
        "hard_keywords": keywords,
        "confidence_threshold": settings.escalation_confidence_threshold,
    })


if __name__ == "__main__":
    # Standalone stdio entrypoint (e.g. for MCP Inspector, or a future
    # standalone Support-Ops-owned deployment of these tools). The app
    # itself talks to this server via the in-memory transport in
    # app/mcp/client.py -- see that module for why.
    mcp.run(transport="stdio")
