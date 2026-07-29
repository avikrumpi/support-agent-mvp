"""
End-to-end-ish tests for a chat turn. LLM calls are mocked at the agent's
import site (app.agents.intent_agent.chat_completion /
app.agents.response_agent.chat_completion) so these run with no API key and
no network. MCP tool calls (CRM lookup, escalation policy) are NOT mocked --
they run for real against the in-memory MCP server and the mock CRM fixture
data, which is exactly the point: that boundary should be exercised by
tests, not stubbed out, since it's the part most likely to break silently
if the tool contract ever drifts from what an agent expects back.
"""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.agents import response_agent
from app.agents.escalation_agent import evaluate as evaluate_escalation
from app.agents.orchestrator import handle_turn
from app.main import app


class FakeChatResult(SimpleNamespace):
    def __init__(self, content, provider="groq", model="llama-3.3-70b-versatile",
                 latency_ms=100, prompt_tokens=40, completion_tokens=15, cost_usd=0.0001):
        super().__init__(content=content, provider=provider, model=model, latency_ms=latency_ms,
                          prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, cost_usd=cost_usd)


@pytest.mark.asyncio
async def test_hard_keyword_always_escalates_regardless_of_confidence():
    # Confidence is high, but the message mentions "lawyer" -- the
    # escalation agent's MCP-fetched policy should still trigger a hard
    # escalation, no LLM call needed to decide this.
    decision = await evaluate_escalation("I'm calling my lawyer about this charge.", intent_confidence=0.95)

    assert decision.escalated is True
    assert decision.hard_triggered is True
    assert "lawyer" in (decision.reason or "")


@pytest.mark.asyncio
async def test_low_confidence_escalates_even_without_keywords():
    decision = await evaluate_escalation("hmm not sure what I mean", intent_confidence=0.1)

    assert decision.escalated is True
    assert decision.hard_triggered is False
    assert "confidence" in (decision.reason or "")


@pytest.mark.asyncio
async def test_high_confidence_no_keywords_does_not_escalate():
    decision = await evaluate_escalation("Where is order ORD-10021?", intent_confidence=0.9)

    assert decision.escalated is False
    assert decision.reason is None


@pytest.mark.asyncio
async def test_response_agent_skips_llm_call_on_hard_escalation(monkeypatch):
    async def fail_if_called(*args, **kwargs):
        raise AssertionError("draft_reply should not call the LLM on a hard escalation")

    monkeypatch.setattr(response_agent, "chat_completion", fail_if_called)

    from app.agents.crm_agent import CRMContext
    from app.agents.escalation_agent import EscalationDecision

    result = await response_agent.draft_reply(
        "I'm calling my lawyer.",
        language="en",
        crm_context=CRMContext(context_text="No account on file for this email.", citations=[]),
        escalation=EscalationDecision(escalated=True, reason="hard keyword", hard_triggered=True, policy={}),
    )

    assert result.generated_by_llm is False
    assert "specialist" in result.reply.lower()


@pytest.mark.asyncio
async def test_orchestrator_grounds_reply_in_crm_and_returns_trace(monkeypatch):
    from app.agents import intent_agent

    async def fake_intent_chat(messages, *, temperature=0.0, json_mode=True, agent_name="llm_call"):
        import json as _json
        return FakeChatResult(_json.dumps({
            "intent": "order_status", "confidence": 0.9,
            "entities": {"order_id": "ORD-10021"}, "reasoning": "asking about order",
        }))

    async def fake_response_chat(messages, *, temperature=0.2, json_mode=False, agent_name="llm_call"):
        return FakeChatResult("Your order ORD-10021 shipped and arrives soon!")

    monkeypatch.setattr(intent_agent, "chat_completion", fake_intent_chat)
    monkeypatch.setattr(response_agent, "chat_completion", fake_response_chat)

    turn = await handle_turn("Where is order ORD-10021?", "amara.olusanya@example.com")

    assert turn.escalated is False
    assert turn.intent.intent == "order_status"
    assert turn.trace_id
    assert len(turn.stage_telemetry) == 4  # intent, crm grounding, escalation, response
    assert any("ORD-10021" in c["detail"] for c in turn.crm_citations)
    assert turn.total_cost_usd > 0  # both LLM calls' cost should be summed


def test_chat_endpoint_end_to_end(monkeypatch):
    """Exercises the whole /api/chat route with both LLM calls (intent +
    response) mocked, so this test runs with no API key and no network. CRM
    grounding and the escalation check go through the real (in-memory) MCP
    server."""
    import json as _json

    from app.agents import intent_agent

    async def fake_intent_chat(messages, *, temperature=0.0, json_mode=True, agent_name="llm_call"):
        return FakeChatResult(_json.dumps({
            "intent": "order_status", "confidence": 0.9,
            "entities": {"order_id": "ORD-10021"}, "reasoning": "asking about order",
        }))

    async def fake_response_chat(messages, *, temperature=0.2, json_mode=False, agent_name="llm_call"):
        return FakeChatResult("Your order ORD-10021 shipped and arrives soon!")

    monkeypatch.setattr(intent_agent, "chat_completion", fake_intent_chat)
    monkeypatch.setattr(response_agent, "chat_completion", fake_response_chat)

    client = TestClient(app)
    resp = client.post("/api/chat", json={
        "message": "Where is order ORD-10021?",
        "customer_email": "amara.olusanya@example.com",
    })

    assert resp.status_code == 200
    body = resp.json()
    assert body["escalated"] is False
    assert body["trace"]["intent"] == "order_status"
    assert body["trace"]["trace_id"]
    assert "conversation_id" in body

    # The trace should now be retrievable from the observability API too.
    trace_resp = client.get(f"/api/observability/traces/{body['trace']['trace_id']}")
    assert trace_resp.status_code == 200
    spans = trace_resp.json()["spans"]
    span_names = {s["name"] for s in spans}
    assert any("intent_agent" in n for n in span_names)
    assert any("mcp_tool:get_crm_account" in n for n in span_names)
