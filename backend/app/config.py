"""
Central configuration for the support agent service.

Everything that changes between local dev, CI, and a real deployment lives
here and is pulled from environment variables (see .env.example at the repo
root). Keeping it in one Pydantic settings object means the rest of the app
never touches os.environ directly, which makes the code easier to test and
harder to misconfigure by accident.
"""
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- LLM provider selection -------------------------------------------------
    # "groq" is the default because it's fast and cheap enough for a support
    # bot that needs sub-second latency. "openai" is kept as a drop-in
    # fallback so the demo still works if a Groq key isn't handy, or if Groq
    # has an outage (see docs/RUNBOOK.md, "Provider failover").
    llm_provider: Literal["groq", "openai"] = "groq"

    groq_api_key: str = ""
    groq_chat_model: str = "llama-3.3-70b-versatile"
    groq_whisper_model: str = "whisper-large-v3"

    openai_api_key: str = ""
    openai_chat_model: str = "gpt-4o-mini"
    openai_whisper_model: str = "whisper-1"

    # If the primary provider errors out (rate limit, timeout, outage), fall
    # back to the secondary one automatically. Off by default in the sample
    # env because most people demoing this will only have one key.
    enable_provider_fallback: bool = False

    # --- Product behaviour -------------------------------------------------
    # Below this confidence the ticket is routed to a human instead of
    # auto-answered, even if the model produced a perfectly fluent reply.
    escalation_confidence_threshold: float = 0.55

    # Hard keyword triggers that always escalate regardless of confidence,
    # e.g. legal threats, self-harm mentions, or explicit refund disputes.
    # Kept simple on purpose -- a real deployment would use a classifier or
    # a moderation endpoint here instead of a keyword list.
    hard_escalation_keywords: str = "lawyer,lawsuit,legal action,fraud,chargeback,suicide,self harm"

    max_conversation_turns_stored: int = 20

    # --- Observability -----------------------------------------------------
    log_level: str = "INFO"
    service_name: str = "support-agent"

    # LangSmith is optional. When langsmith_tracing is off (default), the
    # code path is a plain no-op decorator -- no network call, no dependency
    # on the key being set. Flip it on to get per-call traces (prompts,
    # completions, latency, token usage) in the LangSmith UI without
    # changing any application logic. See docs/RUNBOOK.md.
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "support-agent-mvp"

    # --- Misc ---------------------------------------------------------------
    cors_allow_origins: str = "*"


@lru_cache
def get_settings() -> Settings:
    # lru_cache means the .env file is only parsed once per process, and
    # every module that needs settings gets the same object back.
    return Settings()
