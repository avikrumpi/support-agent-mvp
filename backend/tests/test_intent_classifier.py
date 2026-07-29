"""
These tests mock `chat_completion` rather than the HTTP layer underneath it.
That's a deliberate boundary choice: app/services/intent_classifier.py
should be tested against "what does the LLM provider return", not against
Groq/OpenAI's actual wire format, which is llm_provider.py's job to get
right (and which changes if either vendor tweaks their API).
"""
import json
from types import SimpleNamespace

import pytest

from app.services import intent_classifier


class FakeChatResult(SimpleNamespace):
    pass


@pytest.mark.asyncio
async def test_classify_intent_happy_path(monkeypatch):
    fake_response = json.dumps({
        "intent": "order_status",
        "confidence": 0.92,
        "entities": {"order_id": "ORD-10021"},
        "reasoning": "Customer is asking where their order is.",
    })

    async def fake_chat_completion(messages, *, temperature=0.0, json_mode=True):
        return FakeChatResult(content=fake_response)

    monkeypatch.setattr(intent_classifier, "chat_completion", fake_chat_completion)

    result = await intent_classifier.classify_intent("Where is order ORD-10021?")

    assert result.intent == "order_status"
    assert result.confidence == pytest.approx(0.92)
    assert result.order_id == "ORD-10021"


@pytest.mark.asyncio
async def test_classify_intent_falls_back_to_general_on_bad_json(monkeypatch):
    async def fake_chat_completion(messages, *, temperature=0.0, json_mode=True):
        return FakeChatResult(content="not valid json at all")

    monkeypatch.setattr(intent_classifier, "chat_completion", fake_chat_completion)

    result = await intent_classifier.classify_intent("asdkjhaskjdh")

    assert result.intent == "general_inquiry"
    assert result.confidence == 0.0


@pytest.mark.asyncio
async def test_classify_intent_rejects_unknown_intent_label(monkeypatch):
    fake_response = json.dumps({
        "intent": "make_me_a_sandwich",  # model hallucinated a label outside our enum
        "confidence": 0.8,
        "entities": {},
        "reasoning": "n/a",
    })

    async def fake_chat_completion(messages, *, temperature=0.0, json_mode=True):
        return FakeChatResult(content=fake_response)

    monkeypatch.setattr(intent_classifier, "chat_completion", fake_chat_completion)

    result = await intent_classifier.classify_intent("make me a sandwich")

    assert result.intent == "general_inquiry"
