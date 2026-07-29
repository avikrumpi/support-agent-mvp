"""
Thin wrapper around Groq and OpenAI's chat + transcription APIs.

Both providers expose an OpenAI-compatible `/chat/completions` endpoint, so
rather than pulling in two separate SDKs we talk to both over plain HTTP with
httpx. That keeps the dependency footprint small and makes it obvious
exactly what's being sent over the wire, which matters for a support bot
that handles customer PII.

Nothing here decides *whether* to fall back -- that policy lives in
`chat_completion()` / `transcribe_audio()` at the bottom, driven by
`settings.enable_provider_fallback`. Keeping policy separate from transport
means we can unit test the fallback logic with a fake provider instead of
mocking HTTP calls.
"""
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings
from app.observability import LLM_ERRORS, logger
from app.services.cost_service import estimate_cost
from app.tracing import get_tracer

settings = get_settings()

_RETRYABLE = (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError)


@dataclass
class ChatResult:
    content: str
    prompt_tokens: Optional[int]
    completion_tokens: Optional[int]
    provider: str
    model: str
    latency_ms: int
    cost_usd: float = 0.0


@dataclass
class TranscriptionResult:
    text: str
    provider: str
    latency_ms: int


class LLMProvider(ABC):
    name: str

    @abstractmethod
    async def chat(self, messages: list[dict], *, temperature: float = 0.2,
                    json_mode: bool = False) -> ChatResult: ...

    @abstractmethod
    async def transcribe(self, audio_bytes: bytes, filename: str) -> TranscriptionResult: ...


class _OpenAICompatibleProvider(LLMProvider):
    """Shared implementation for Groq and OpenAI -- their chat + Whisper
    endpoints have identical request/response shapes."""

    base_url: str
    api_key: str
    chat_model: str
    whisper_model: str

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    async def chat(self, messages: list[dict], *, temperature: float = 0.2,
                    json_mode: bool = False) -> ChatResult:
        start = time.perf_counter()
        body = {
            "model": self.chat_model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=body,
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as exc:
            LLM_ERRORS.labels(provider=self.name).inc()
            logger.error(
                "llm_http_error",
                extra={"provider": self.name, "status": exc.response.status_code,
                       "body": exc.response.text[:500]},
            )
            raise
        except _RETRYABLE:
            LLM_ERRORS.labels(provider=self.name).inc()
            raise

        latency_ms = int((time.perf_counter() - start) * 1000)
        choice = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return ChatResult(
            content=choice,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            provider=self.name,
            model=self.chat_model,
            latency_ms=latency_ms,
        )

    async def transcribe(self, audio_bytes: bytes, filename: str) -> TranscriptionResult:
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.base_url}/audio/transcriptions",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    data={"model": self.whisper_model},
                    files={"file": (filename, audio_bytes)},
                )
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as exc:
            LLM_ERRORS.labels(provider=self.name).inc()
            logger.error(
                "transcription_http_error",
                extra={"provider": self.name, "status": exc.response.status_code},
            )
            raise

        latency_ms = int((time.perf_counter() - start) * 1000)
        return TranscriptionResult(text=data.get("text", ""), provider=self.name, latency_ms=latency_ms)


class GroqProvider(_OpenAICompatibleProvider):
    name = "groq"
    base_url = "https://api.groq.com/openai/v1"

    def __init__(self) -> None:
        self.api_key = settings.groq_api_key
        self.chat_model = settings.groq_chat_model
        self.whisper_model = settings.groq_whisper_model


class OpenAIProvider(_OpenAICompatibleProvider):
    name = "openai"
    base_url = "https://api.openai.com/v1"

    def __init__(self) -> None:
        self.api_key = settings.openai_api_key
        self.chat_model = settings.openai_chat_model
        self.whisper_model = settings.openai_whisper_model


def _build_providers() -> tuple[LLMProvider, Optional[LLMProvider]]:
    """Returns (primary, fallback_or_none) based on config."""
    primary = GroqProvider() if settings.llm_provider == "groq" else OpenAIProvider()
    fallback = None
    if settings.enable_provider_fallback:
        fallback = OpenAIProvider() if settings.llm_provider == "groq" else GroqProvider()
    return primary, fallback


_primary, _fallback = _build_providers()


async def chat_completion(messages: list[dict], *, temperature: float = 0.2,
                            json_mode: bool = False, agent_name: str = "llm_call") -> ChatResult:
    """Entry point every agent should call instead of touching a provider
    directly. Handles the primary -> fallback hop so callers don't have to
    know two providers exist, and attaches a cost estimate to every result
    so callers don't have to know the pricing table exists either.

    Tracing deliberately does NOT happen in here -- see each agent's own
    call site (e.g. app/agents/intent_agent.py) for the `tracer.span(...)`
    wrapping instead. That's not an arbitrary choice: this codebase's test
    suite mocks `chat_completion` at this exact boundary (see
    tests/test_intent_agent.py's docstring for why), and if the span lived
    in here, every test that mocks this function would silently produce a
    pipeline with no trace at all -- a footgun that's easy to miss until a
    demo shows an empty observability page. Putting the span in the agent
    means the same code path traces whether the LLM call is real or
    mocked."""
    try:
        result = await _primary.chat(messages, temperature=temperature, json_mode=json_mode)
    except Exception:
        if _fallback is None:
            raise
        logger.warning("llm_fallback_triggered", extra={"from": _primary.name, "to": _fallback.name})
        result = await _fallback.chat(messages, temperature=temperature, json_mode=json_mode)

    cost = estimate_cost(result.provider, result.model, result.prompt_tokens, result.completion_tokens)
    result.cost_usd = cost.usd
    return result


async def transcribe_audio(audio_bytes: bytes, filename: str) -> TranscriptionResult:
    tracer = get_tracer()
    with tracer.span(name="mcp_free_tool:transcribe_audio", run_type="tool",
                       inputs={"filename": filename, "bytes": len(audio_bytes)}) as span:
        try:
            result = await _primary.transcribe(audio_bytes, filename)
        except Exception:
            if _fallback is None:
                raise
            logger.warning("transcription_fallback_triggered", extra={"from": _primary.name, "to": _fallback.name})
            result = await _fallback.transcribe(audio_bytes, filename)
        span.set_outputs({"provider": result.provider, "latency_ms": result.latency_ms, "chars": len(result.text)})
    return result
