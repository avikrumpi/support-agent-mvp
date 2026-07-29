"""
Optional LangSmith tracing.

Why a hand-rolled wrapper instead of just decorating everything with
`@traceable` directly: we want the app to run identically whether or not
LangSmith is configured, including in CI and in this sandbox, where there's
no LangSmith key and no network path to smith.langchain.com. `traced()`
below degrades to a plain pass-through when tracing is off, so nothing
upstream needs an `if settings.langsmith_tracing` check scattered through
business logic.

When enabled (LANGSMITH_TRACING=true + LANGSMITH_API_KEY set), every LLM
call is wrapped as a named run with its inputs, outputs, latency, and token
usage, so a reviewer can open a run in the LangSmith UI and see exactly what
prompt produced what completion for a given ticket -- the same explainability
trace the API returns, just also queryable/searchable across a whole
project's history instead of one request at a time.
"""
import functools
import os
from typing import Any, Callable

from app.config import get_settings

settings = get_settings()

_client = None
_traceable = None

if settings.langsmith_tracing and settings.langsmith_api_key:
    # Only import + touch the SDK if tracing is actually turned on.
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")
    os.environ.setdefault("LANGCHAIN_API_KEY", settings.langsmith_api_key)
    os.environ.setdefault("LANGCHAIN_PROJECT", settings.langsmith_project)
    try:
        from langsmith import traceable as _traceable  # type: ignore
    except ImportError:
        _traceable = None


def traced(run_type: str, name: str) -> Callable:
    """Decorator factory. Use like:

        @traced(run_type="llm", name="intent_classifier")
        async def classify_intent(message: str) -> IntentResult: ...

    If LangSmith isn't configured, this is functionally a no-op identity
    decorator -- zero added latency, zero network calls.
    """

    def decorator(fn: Callable) -> Callable:
        if _traceable is None:
            return fn
        return _traceable(run_type=run_type, name=name)(fn)  # type: ignore

    return decorator


def is_enabled() -> bool:
    return _traceable is not None
