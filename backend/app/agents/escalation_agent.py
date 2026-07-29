"""
Escalation Policy Agent.

Escalation logic is intentionally simple and intentionally *not* buried
inside the LLM prompt: a keyword check runs first (cheap, deterministic,
auditable), then a confidence-threshold check on the intent classification.
Anything a support lead needs to justify to a customer ("why did a bot
handle this?") should be traceable to one of these two checks, not to
opaque model behaviour.

What changed from the original `response_generator._check_hard_escalation`:
the policy itself (hard keyword list, confidence threshold) is now fetched
from the `get_escalation_policy` MCP tool rather than read directly from
`settings`. That's a deliberate design choice, not just refactoring for its
own sake: a real Support Ops team would own and revise this policy
independently of the agent codebase, and routing it through MCP is what
makes that swap a one-file change (app/mcp/server.py) instead of a change
to this agent.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.mcp.client import call_tool


@dataclass
class EscalationDecision:
    escalated: bool
    reason: str | None
    hard_triggered: bool
    policy: dict


async def evaluate(message: str, intent_confidence: float) -> EscalationDecision:
    policy = await call_tool("get_escalation_policy", {})
    hard_keywords = policy.get("hard_keywords", [])
    threshold = policy.get("confidence_threshold", 0.55)

    lowered = message.lower()
    hard_reason = None
    for keyword in hard_keywords:
        if keyword and keyword in lowered:
            hard_reason = f"message contains escalation keyword: '{keyword}'"
            break

    if hard_reason:
        return EscalationDecision(escalated=True, reason=hard_reason, hard_triggered=True, policy=policy)

    if intent_confidence < threshold:
        reason = f"intent confidence {intent_confidence:.2f} below threshold {threshold:.2f}"
        return EscalationDecision(escalated=True, reason=reason, hard_triggered=False, policy=policy)

    return EscalationDecision(escalated=False, reason=None, hard_triggered=False, policy=policy)
