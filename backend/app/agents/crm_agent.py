"""
CRM Grounding Agent.

Builds the CRM context the response agent grounds its reply in, by calling
the `get_crm_account` / `get_crm_order` MCP tools (app/mcp/server.py) --
never by importing `crm_service` directly. This is a non-LLM agent: given
an email and (optionally) an order ID extracted by the intent agent, it
decides which lookups to make and assembles a plain-text context block plus
a structured citation list for the explainability trace.

Splitting this out of what used to be `response_generator._build_crm_context`
means the orchestrator can time and trace the "how did we ground this reply"
step independently of "how did we draft the reply" -- two different
questions with two different failure modes (a CRM miss vs. a bad
generation) that a support lead debugging a bad reply would want to tell
apart.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.mcp.client import call_tool


@dataclass
class CRMContext:
    context_text: str
    citations: list[dict] = field(default_factory=list)
    account_found: bool = False


async def build_context(customer_email: str | None, order_id: str | None) -> CRMContext:
    if not customer_email:
        return CRMContext(context_text="No account on file for this email.", citations=[])

    account = await call_tool("get_crm_account", {"email": customer_email})
    if not account.get("found"):
        return CRMContext(context_text="No account on file for this email.", citations=[])

    citations = [{"source": "mcp.get_crm_account", "detail": f"{account['name']} ({account['plan']} plan)"}]
    lines = [f"Customer: {account['name']} -- {account['plan']} plan, member since {account['member_since']}."]

    if order_id:
        order = await call_tool("get_crm_order", {"email": customer_email, "order_id": order_id})
        if order.get("found"):
            lines.append(
                f"Order {order['order_id']}: {order['item']}, status={order['status']}, eta={order['eta']}."
            )
            citations.append({"source": "mcp.get_crm_order", "detail": f"{order['order_id']} ({order['status']})"})
        else:
            lines.append(f"No order found matching '{order_id}' on this account.")
    else:
        lines.append(
            "Recent orders: "
            + "; ".join(f"{o['order_id']} ({o['status']})" for o in account["orders"])
        )
        citations.append({"source": "mcp.get_crm_account", "detail": "recent order list"})

    return CRMContext(context_text="\n".join(lines), citations=citations, account_found=True)
