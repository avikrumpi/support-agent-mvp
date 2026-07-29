"""
Application entrypoint.

Kept deliberately thin: this file wires routers, middleware, and the static
frontend together, and nothing else. Business logic lives in app/agents/
(the four agents + orchestrator) and app/services/, request/response shape
lives in app/schemas.py -- if you're looking for "how does the bot decide
to escalate", you want app/agents/escalation_agent.py, not here.
"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.observability import logger
from app.routers import chat, health, metrics, observability, tickets, voice

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        "service_started",
        extra={"provider": settings.llm_provider, "fallback_enabled": settings.enable_provider_fallback},
    )
    yield


app = FastAPI(
    title="Omnichannel Support Agent -- MVP",
    description="Reference implementation: agentic support chat with intent routing, "
                 "CRM grounding, escalation, and explainability.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_allow_origins.split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(chat.router)
app.include_router(voice.router)
app.include_router(tickets.router)
app.include_router(metrics.router)
app.include_router(observability.router)

_CANDIDATE_FRONTEND_DIRS = [
    # Docker layout: Dockerfile does `COPY backend/app ./app` + `COPY frontend
    # ./frontend`, which flattens the `backend/` layer -- inside the
    # container this file lives at /srv/app/main.py, with frontend/ as a
    # *sibling* of app/ (two levels up from this file, not three).
    Path(__file__).resolve().parent.parent / "frontend",
    # Local dev layout: this file lives at <repo>/backend/app/main.py, with
    # frontend/ at the repo root (three levels up from this file).
    Path(__file__).resolve().parent.parent.parent / "frontend",
]
_FRONTEND_DIR = next((p for p in _CANDIDATE_FRONTEND_DIRS if p.exists()), None)

if _FRONTEND_DIR is not None:
    # Serve the demo UI (chat page + React flow dashboard) from the same
    # origin as the API so there's no CORS setup needed for local/demo use.
    # In a real deployment you'd more likely serve the frontend from a CDN
    # and keep this API headless -- see docs/ARCHITECTURE.md.
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
else:
    # Don't fail silently here -- a missing frontend mount previously
    # produced a bare 404 on "/" with nothing in the logs explaining why.
    logger.warning(
        "frontend_dir_not_found",
        extra={"tried": [str(p) for p in _CANDIDATE_FRONTEND_DIRS]},
    )
