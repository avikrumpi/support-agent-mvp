# Runbook

Operational procedures for running and troubleshooting this service. Written
for whoever's on call for the demo/pilot, not just the person who built it.

## Running it

### Locally, without Docker
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp ../.env.example ../.env   # then fill in GROQ_API_KEY (or OPENAI_API_KEY)
uvicorn app.main:app --reload --port 8000
```
Open http://localhost:8000 for the chat UI, http://localhost:8000/flow.html
for the dashboard.

### With Docker
```bash
cp .env.example .env         # fill in at least one API key
docker compose up --build
```
Same URLs, same port.

### Running tests / eval
```bash
cd backend
pip install -r requirements-dev.txt
pytest                        # unit tests, fully mocked, no API key needed
python ../eval/run_eval.py    # real pipeline run, needs a real API key
```

## Getting an API key

- **Groq** (default provider): console.groq.com -> API Keys. Free tier is
  generous enough for demo traffic.
- **OpenAI**: platform.openai.com -> API Keys. Needed only if
  `LLM_PROVIDER=openai`, or as a fallback (`ENABLE_PROVIDER_FALLBACK=true`).

Never commit `.env`. It's in `.gitignore`; if a key leaks anyway, revoke it
from the provider's console immediately and issue a new one.

## Common issues

**"Couldn't reach the support agent service" in the chat UI**
The backend isn't running or crashed. Check `docker compose logs -f` (or the
terminal running uvicorn) for the last error. Most common cause: missing or
invalid API key -- the first LLM call will fail with a 401 from the
provider, visible as `llm_http_error` in the structured logs.

**Every message gets escalated**
Check `ESCALATION_CONFIDENCE_THRESHOLD` in `.env` -- if it's set too high
(close to 1.0), even confident classifications will fall below it. Also
check the "why this reply?" trace panel; it names the exact reason
(`intent confidence X below threshold Y`, or a specific keyword match).

**Voice input doesn't transcribe**
1. Confirm the browser actually got microphone permission (browser will
   prompt on first use; check the address-bar permission icon if it silently
   failed).
2. Check `/api/voice/transcribe` logs for `transcription_http_error` --
   Groq/OpenAI's Whisper endpoints reject some codecs; the UI records as
   `audio/webm`, which both support, so this usually means a bad or expired
   API key rather than a format issue.

**Provider outage / high error rate from Groq or OpenAI**
1. Check the provider's status page first.
2. Set `ENABLE_PROVIDER_FALLBACK=true` and fill in the other provider's key
   in `.env`, then restart -- `chat_completion()` will retry on the fallback
   provider automatically after this (see `app/services/llm_provider.py`).
   This does NOT require a code change, only a config + restart.
3. Watch `support_agent_llm_errors_total` on `/metrics` (labeled by
   provider) to confirm the failover is actually taking effect.

**Latency creeping up**
Check the `latency_ms` field in recent structured logs, or the
`support_agent_chat_latency_seconds` histogram on `/metrics`, or just watch
the flow dashboard's "Avg latency" card update live -- or pick the slow
turn's trace from the "Recent turns" table (click "view ↑") to see the
per-agent waterfall and find out which of the four agents was actually
slow, rather than guessing. Two LLM calls happen per turn (intent +
response) -- if only one agent is slow, the provider's status page is the
first thing to check; if the MCP tool calls are slow, that's a bug (they're
in-memory and should be sub-millisecond) worth filing, not a provider issue.

**MCP tool call fails or returns unexpected data**
Every MCP tool call is its own trace span (`mcp_tool:get_crm_account`,
etc.) -- check it on the flow page's waterfall or via
`GET /api/observability/traces/{trace_id}` for the exact arguments (email
is masked in the trace, see below) and whether it errored. Since the MCP
server (`app/mcp/server.py`) runs in-process over an in-memory transport,
there's no network hop to debug -- a failure here almost always means
either `backend/app/data/mock_crm.json` is missing/malformed, or an agent
passed an unexpected argument shape. Both `crm_agent.py` and
`escalation_agent.py` catch nothing on purpose: an MCP failure should
surface as a real 500, not silently degrade to "no CRM context found",
since that's a correctness bug worth seeing immediately in a demo.

**Need more/different demo accounts**
`backend/app/data/mock_crm.json` is regenerated (not hand-edited) by
`python -m app.data.generate_mock_crm` from inside `backend/`. It's
deterministic (seeded), and preserves the three original accounts
referenced in this README and in `eval/eval_dataset.jsonl` -- add more by
raising the `n_synthetic` argument in `build_full_dataset()`, or hand-edit
the JSON after generating if you need a specific scenario (e.g. a
guaranteed-delayed order) for a demo script.

## Provider failover

`app/services/llm_provider.py` builds a primary provider from
`LLM_PROVIDER`, and -- only if `ENABLE_PROVIDER_FALLBACK=true` -- a
secondary from the other one. Any exception from the primary (timeout,
5xx, connection error; see `_RETRYABLE` in that file) triggers one retry on
the fallback, logged as `llm_fallback_triggered`. There's no automatic
fail-back to the primary once it recovers -- restart the service (or wait
for the next deploy) once the primary is confirmed healthy again.

## Enabling LangSmith tracing

1. Get a key at smith.langchain.com.
2. In `.env`: `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY=<key>`,
   optionally change `LANGSMITH_PROJECT`.
3. Restart the service. The flow dashboard's Observability panel will flip
   from "off" to "on -- project ...", confirming it took effect.
4. No code changes needed -- `app/tracing.py` opens a LangSmith run for
   every agent's LLM/MCP-tool span based on these env vars alone. Each
   agent shows up as its own named run (`llm_call:intent_agent`,
   `mcp_tool:get_crm_account`, etc.) rather than one generic run, so you can
   filter/compare by agent directly in the LangSmith UI.
5. This is purely additive -- the in-memory trace store behind
   `/api/observability/traces` (and the flow page's waterfall) works
   identically whether or not LangSmith is configured.

## Rotating API keys

1. Generate a new key in the provider's console.
2. Update `.env` (or your secrets manager / deployment's env vars).
3. Restart the container -- keys are read once at startup via
   `get_settings()` (cached with `lru_cache`), not re-read live.
4. Revoke the old key only after confirming the new one works (send a test
   message through the chat UI, or `curl -X POST localhost:8000/api/chat
   -d '{"message":"hello"}' -H 'Content-Type: application/json'`).

## Data & privacy notes

- Conversations, tickets, and the metrics window are all in-memory and
  cleared on every restart -- see `docs/ARCHITECTURE.md`'s limitations
  table before treating this as a system of record.
- Customer email is used only for CRM lookups; it is not written to
  structured logs or LangSmith traces (those key on `conversation_id`
  instead). MCP tool call spans (`app/mcp/client.py::_redact_for_trace`)
  mask it to `xx***@domain` before it becomes a trace input, since those
  tools take email as a literal argument -- if you extend logging or add a
  new MCP tool that takes PII as an argument, keep that pattern.
- The mock CRM data in `backend/app/data/mock_crm.json` is entirely
  fictional -- safe to commit, safe to demo with.
