"""
Observability primitives: structured logs + Prometheus metrics.

The design goal here is simple: every request should leave a trail that lets
someone answer "what happened, how long did it take, and what did it cost"
without attaching a debugger. We deliberately don't pull in a full tracing
stack (OpenTelemetry, etc.) for this MVP -- that's called out as a follow-up
in docs/ARCHITECTURE.md -- but the log shape below is written so it slots
into one later without a rewrite.
"""
import json
import logging
import sys
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

from prometheus_client import Counter, Histogram

from app.config import get_settings

settings = get_settings()

# --- structured logging -----------------------------------------------------

logger = logging.getLogger(settings.service_name)
logger.setLevel(settings.log_level)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        # Anything passed via extra={...} gets merged in flat, e.g.
        # request_id, latency_ms, intent, provider.
        for key, value in record.__dict__.items():
            if key in ("args", "msg", "levelname", "levelno", "name", "pathname",
                       "filename", "module", "exc_info", "exc_text", "stack_info",
                       "lineno", "funcName", "created", "msecs", "relativeCreated",
                       "thread", "threadName", "processName", "process"):
                continue
            payload.setdefault(key, value)
        return json.dumps(payload, default=str)


_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(_JsonFormatter())
if not logger.handlers:
    logger.addHandler(_handler)


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


# --- Prometheus metrics -------------------------------------------------------

CHAT_REQUESTS = Counter(
    "support_agent_chat_requests_total",
    "Total chat messages processed",
    labelnames=["intent", "escalated"],
)

CHAT_LATENCY = Histogram(
    "support_agent_chat_latency_seconds",
    "End-to-end latency for a chat turn, including the LLM call",
    buckets=(0.25, 0.5, 1, 2, 3, 5, 8, 13, 21),
)

LLM_ERRORS = Counter(
    "support_agent_llm_errors_total",
    "LLM provider call failures",
    labelnames=["provider"],
)

TRANSCRIPTION_LATENCY = Histogram(
    "support_agent_transcription_latency_seconds",
    "Latency for speech-to-text calls",
)


@contextmanager
def timed(histogram: Histogram) -> Iterator[None]:
    start = time.perf_counter()
    try:
        yield
    finally:
        histogram.observe(time.perf_counter() - start)
