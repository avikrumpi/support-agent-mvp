"""
Rolling metrics aggregator for the flow/observability dashboard.

Prometheus (see observability.py) is the source of truth for anything you'd
actually alert on in production. This module exists for a different job: it
keeps the last N request traces in memory, in plain JSON, so the React flow
page can poll one lightweight endpoint and render "what just happened"
without standing up a Prometheus + Grafana stack for a demo. Same
known-limitation caveat as ticket_service.py applies: process-local, resets
on restart.
"""
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from threading import Lock

_MAX_RECENT = 50


@dataclass
class TurnRecord:
    timestamp: str
    conversation_id: str
    trace_id: str
    intent: str
    confidence: float
    provider: str
    model: str
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: float
    latency_ms: int
    escalated: bool
    escalation_reason: str | None


class MetricsAggregator:
    def __init__(self) -> None:
        self._recent: deque[TurnRecord] = deque(maxlen=_MAX_RECENT)
        self._lock = Lock()

    def record(self, record: TurnRecord) -> None:
        with self._lock:
            self._recent.append(record)

    def summary(self) -> dict:
        with self._lock:
            recent = list(self._recent)

        if not recent:
            return {
                "recent_turns": [],
                "totals": {
                    "total_requests": 0, "total_cost_usd": 0.0,
                    "avg_latency_ms": 0, "escalation_rate": 0.0,
                },
            }

        total_cost = sum(r.cost_usd for r in recent)
        avg_latency = sum(r.latency_ms for r in recent) / len(recent)
        escalation_rate = sum(1 for r in recent if r.escalated) / len(recent)

        return {
            "recent_turns": [asdict(r) for r in reversed(recent)],
            "totals": {
                "total_requests": len(recent),
                "total_cost_usd": round(total_cost, 6),
                "avg_latency_ms": round(avg_latency, 1),
                "escalation_rate": round(escalation_rate, 3),
            },
        }


metrics_aggregator = MetricsAggregator()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
