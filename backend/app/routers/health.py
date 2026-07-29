from fastapi import APIRouter

from app.config import get_settings

router = APIRouter(tags=["health"])
settings = get_settings()


@router.get("/healthz")
def healthz() -> dict:
    """Liveness/readiness probe. Deliberately doesn't call the LLM provider
    on every check -- that would burn quota just to answer 'is this pod up'.
    See docs/RUNBOOK.md for the deeper provider-connectivity check."""
    return {
        "status": "ok",
        "service": settings.service_name,
        "llm_provider": settings.llm_provider,
    }
