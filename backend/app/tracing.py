"""
Tracing layer.

This replaces the old `app/services/langsmith_service.py` single-purpose
decorator with something that does two things on every traced span:

  1. If LangSmith is configured (LANGSMITH_TRACING=true + LANGSMITH_API_KEY),
     open a real LangSmith run via `langsmith.run_helpers.trace`, so every
     agent's LLM/tool call shows up as its own named run in the LangSmith
     UI -- distinguishable by agent, not lumped into one generic
     "chat_completion" run like the previous decorator produced.
  2. Regardless of LangSmith, always append a flat span record to an
     in-process `TraceStore` so the new "system & data flow" page has a
     real per-turn latency/cost waterfall to render even when a LangSmith
     key isn't configured. This is the layer the new
     `app/routers/observability.py` endpoints read from.

The two are intentionally decoupled: LangSmith is the deep-dive tool for an
engineer; the local TraceStore is the lightweight feed for the live UI --
same split the rest of this app already makes between Prometheus (source of
truth for alerting) and `metrics_aggregator.py` (lightweight feed for the
bundled dashboard).
"""
from __future__ import annotations

import contextlib
import contextvars
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings

settings = get_settings()

_LANGSMITH_AVAILABLE = False
if settings.langsmith_tracing and settings.langsmith_api_key:
    try:
        from langsmith.run_helpers import trace as ls_trace

        _LANGSMITH_AVAILABLE = True
    except ImportError:
        _LANGSMITH_AVAILABLE = False


@dataclass
class Span:
    span_id: str
    trace_id: str
    name: str
    run_type: str  # "llm" | "tool" | "chain"
    inputs: dict[str, Any]
    outputs: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    start_ts: float = field(default_factory=time.time)
    end_ts: float | None = None
    error: str | None = None

    def set_outputs(self, outputs: dict[str, Any]) -> None:
        self.outputs = outputs

    def to_dict(self) -> dict[str, Any]:
        return {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "name": self.name,
            "run_type": self.run_type,
            "inputs": self.inputs,
            "outputs": self.outputs,
            "metadata": self.metadata,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "duration_ms": round((self.end_ts - self.start_ts) * 1000, 2) if self.end_ts else None,
            "error": self.error,
        }


class TraceStore:
    """In-memory ring-buffer trace store. Same known-limitation caveat as
    `ticket_service.py` and `metrics_aggregator.py`: process-local, resets
    on restart -- fine for this MVP's dashboard, see docs/ARCHITECTURE.md
    for the production note on persisting traces."""

    def __init__(self, max_traces: int = 200) -> None:
        self._traces: dict[str, list[Span]] = {}
        self._order: list[str] = []

    def start_trace(self) -> str:
        trace_id = uuid.uuid4().hex[:16]
        self._traces[trace_id] = []
        self._order.append(trace_id)
        if len(self._order) > 200:
            oldest = self._order.pop(0)
            self._traces.pop(oldest, None)
        return trace_id

    def add_span(self, trace_id: str, span: Span) -> None:
        self._traces.setdefault(trace_id, [])
        self._traces[trace_id].append(span)

    def get_trace(self, trace_id: str) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self._traces.get(trace_id, [])]

    def list_traces(self, limit: int = 20) -> list[str]:
        return list(reversed(self._order))[:limit]

    def summary(self, trace_id: str) -> dict[str, Any]:
        spans = self._traces.get(trace_id, [])
        total_cost = sum(s.outputs.get("cost_usd", 0.0) for s in spans if s.outputs)
        total_latency = sum(s.to_dict()["duration_ms"] or 0 for s in spans)
        llm_calls = [s for s in spans if s.run_type == "llm"]
        tool_calls = [s for s in spans if s.run_type == "tool"]
        return {
            "trace_id": trace_id,
            "span_count": len(spans),
            "llm_call_count": len(llm_calls),
            "tool_call_count": len(tool_calls),
            "total_cost_usd": round(total_cost, 6),
            "total_latency_ms": round(total_latency, 1),
        }


_store = TraceStore()
_active_trace_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("active_trace_id", default=None)


def get_trace_store() -> TraceStore:
    return _store


class Tracer:
    """Facade used by llm_provider.py and the MCP client. Use as:

        with tracer.span("llm_call:intent_agent", run_type="llm", inputs={...}) as span:
            ...
            span.set_outputs({...})

    Uses a contextvar (not a plain module global) to track the active trace
    ID, because FastAPI/Starlette may interleave multiple concurrent
    requests on the same event loop -- a plain global would leak one
    request's trace ID into another's spans under load.
    """

    def start_new_trace(self) -> str:
        trace_id = _store.start_trace()
        _active_trace_var.set(trace_id)
        return trace_id

    def get_active_trace(self) -> str:
        trace_id = _active_trace_var.get()
        if trace_id is None:
            trace_id = _store.start_trace()
            _active_trace_var.set(trace_id)
        return trace_id

    @contextlib.contextmanager
    def span(self, name: str, run_type: str = "chain", inputs: dict[str, Any] | None = None,
             metadata: dict[str, Any] | None = None):
        trace_id = self.get_active_trace()
        span = Span(
            span_id=uuid.uuid4().hex[:12],
            trace_id=trace_id,
            name=name,
            run_type=run_type,
            inputs=inputs or {},
            metadata=metadata or {},
        )

        ls_ctx = None
        if _LANGSMITH_AVAILABLE:
            ls_ctx = ls_trace(
                name=name,
                run_type=run_type if run_type in ("llm", "chain", "tool", "retriever") else "chain",
                project_name=settings.langsmith_project,
                inputs=inputs or {},
                metadata=metadata or {},
            )
            ls_ctx.__enter__()

        try:
            yield span
        except Exception as e:  # noqa: BLE001
            span.error = str(e)
            raise
        finally:
            span.end_ts = time.time()
            _store.add_span(trace_id, span)
            if ls_ctx is not None:
                with contextlib.suppress(Exception):
                    ls_ctx.__exit__(None, None, None)


_tracer = Tracer()


def get_tracer() -> Tracer:
    return _tracer


def langsmith_enabled() -> bool:
    return _LANGSMITH_AVAILABLE
