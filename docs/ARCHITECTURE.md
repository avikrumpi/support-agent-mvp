# Architecture

## What this is

A minimal but real reference implementation of an agentic customer support
system: a chat/voice frontend, a FastAPI backend that classifies intent,
grounds replies in CRM data, decides on escalation, and reports why -- plus
a React dashboard that shows the pipeline live, with latency, cost, and
security posture.

It's scoped to demonstrate the pattern end-to-end, not to be a
drop-in production system. See "Known limitations" below for exactly where
the corners were cut and what replaces each one.

## Request flow

```
Client (chat or mic)
   │  text, or audio -> /api/voice/transcribe -> text
   ▼
FastAPI Gateway (/api/chat)
   │
   ▼
Orchestrator (app/agents/orchestrator.py) -- one parent trace per turn
   │
   ├─▶ Intent Agent ------------------------┐  LLM call #1 (temperature 0, JSON mode)
   │      returns: intent, confidence,      │  -> classifies into 6 intents,
   │      extracted entities (order_id)     │     extracts order_id if present
   │
   ├─▶ CRM Grounding Agent ◀── MCP ──▶ MCP Tool Server
   │      get_crm_account / get_crm_order        (app/mcp/server.py)
   │      account + order context, cited in the trace
   │
   ├─▶ Escalation Agent ◀── MCP ──▶ MCP Tool Server
   │      get_escalation_policy                  hard keyword list + confidence
   │      hard keyword match  -> always escalate  threshold, fetched live --
   │      confidence < threshold -> escalate       not hardcoded in agent code
   │
   ├─▶ Response Agent -----------------------┐  LLM call #2 (temperature 0.3)
   │      drafts reply grounded in CRM       │  -> skipped for hard-keyword
   │      context, in the customer's         │     escalations (fixed handoff
   │      detected language                  │     message instead, see below)
   │
   ├─▶ Ticket Store (in-memory)
   │      appends the turn, flips status to "escalated" if triggered
   │
   └─▶ Metrics Aggregator + Prometheus + local TraceStore + (optional) LangSmith
          -> feeds /api/metrics/summary and /api/observability/* (React dashboard)
             and /metrics (ops)
```

**Four agents, not one pipeline function.** The original MVP had two LLM calls
threaded through a single `generate_response()` function that also did CRM
lookups and the escalation check inline. That's been split into four
single-purpose agents (`app/agents/intent_agent.py`, `crm_agent.py`,
`escalation_agent.py`, `response_agent.py`) coordinated by
`app/agents/orchestrator.py`. The reasons this split matters, not just
tidiness for its own sake:

- **Separate failure modes get separate traces.** A bad reply caused by a
  CRM miss looks completely different in the trace waterfall (flow page)
  from a bad reply caused by a low-quality generation -- that distinction
  was invisible before, when both lived in one function with one combined
  latency number.
- **MCP makes the CRM and the escalation policy governed, swappable
  resources.** Neither agent imports `crm_service` or reads
  `settings.hard_escalation_keywords` directly anymore -- they call
  `get_crm_account`/`get_crm_order`/`get_escalation_policy` over MCP
  (`app/mcp/server.py`, in-memory transport -- see `app/mcp/client.py` for
  why not a stdio subprocess). That's what lets a real CRM system or a
  Support-Ops-owned policy service replace either later without touching
  agent code.
- **Cost/latency are now attributed correctly.** The original
  `estimate_cost()` call only ever saw the response-generation call's token
  counts -- the intent classifier's LLM call was invisible to the cost
  dashboard. The orchestrator now sums both agents' costs per turn, and the
  flow page's trace waterfall shows each agent's cost individually.

Two LLM calls per turn is still a deliberate design choice: splitting "what
does the customer want" from "what should we say back" makes both
explainability and future routing changes (e.g., skip generation entirely
for some intents) a small, local change instead of parsing structure back
out of a conversational response.

## Why hard-keyword escalation bypasses the LLM entirely

For messages that mention legal action, fraud, or self-harm, the system
returns a fixed, pre-reviewed handoff message instead of letting the model
free-write a reply. This is a policy decision, not a technical limitation:
on legally or emotionally sensitive topics, an auditable fixed string is
safer than a fluent-but-improvised one, even from a well-prompted model.

## Explainability

Every `/api/chat` response includes a `trace` object: intent + confidence,
detected language, which CRM fields were used (with source labels, so a
reviewer can tell "this reply's order status claim came from crm.order
ORD-10021" rather than trusting the model's word for it), whether/why
escalation triggered, and the provider/model/latency/token counts. The chat
UI surfaces this as a collapsible "why this reply?" panel; the same data
feeds the "Recent turns" table on the flow dashboard.

## Observability

- **Prometheus** (`/metrics`): request counts by intent/escalation,
  latency histograms, LLM error counts. Point a real Prometheus/Grafana
  stack at this in any non-demo deployment.
- **Structured JSON logs**: every log line is one JSON object
  (`app/observability.py`), so they're greppable/parseable without a log
  shipper doing regex gymnastics.
- **Per-agent trace store + LangSmith** (`app/tracing.py`): every LLM call
  and every MCP tool call is captured as its own named span (`llm_call:
  intent_agent`, `mcp_tool:get_crm_account`, etc.), nested under one parent
  trace per turn. Two sinks, always both active for the local one:
  - An in-process `TraceStore` (always on, zero config) that
    `app/routers/observability.py` reads from -- this is what powers the
    trace waterfall on the flow dashboard, and it works identically whether
    or not LangSmith is configured.
  - LangSmith (optional, off by default): when `LANGSMITH_TRACING=true`
    and a key is set, the same spans are also opened as named LangSmith
    runs, so each agent shows up distinctly in the LangSmith UI rather than
    one generic "chat_completion" run.
- **Cost estimation** (`app/services/cost_service.py`): a small
  per-model pricing table converts token counts into an estimated USD cost,
  computed once per LLM call inside `llm_provider.chat_completion()` and
  attributed to whichever agent made the call. Labeled as an *estimate*
  everywhere it appears -- reconcile against your provider's actual billing
  export for anything that matters financially.

## MCP (Model Context Protocol)

`app/mcp/server.py` exposes three tools -- `get_crm_account`,
`get_crm_order`, `get_escalation_policy` -- backed by the same mock CRM file
and settings object as before, but now reachable only through the protocol,
not by direct import. `app/mcp/client.py` talks to that server over an
**in-memory** transport (`mcp.shared.memory`) rather than a spawned stdio
subprocess: this app already does structured JSON logging to stdout, and a
stdio MCP transport requires stdout to be *exclusively* the JSON-RPC
channel, so a subprocess here would be one stray print statement away from
a hung client. The server is still fully runnable standalone
(`python -m app.mcp.server`, real stdio transport) for use with MCP
Inspector or a future standalone deployment -- the app itself just doesn't
use that path internally. Swapping either tool's backing data source (a
real CRM, a real policy service) is a change to `app/mcp/server.py` only.

## Frontend

Two static pages, no build step, served directly by FastAPI:

- `index.html` / `app.js` -- the chat UI. Plain JS on purpose: it's a thin
  client over the API with no framework-worthy state management.
- `flow.html` / `flow.jsx` -- the React system/data-flow dashboard: the
  multi-agent + MCP pipeline diagram, a per-turn agent trace waterfall
  (latency and cost, broken down by agent and by MCP tool call), security
  posture, and the recent-turns table. Uses React + Babel-in-browser from a
  CDN so there's no Node build step for the demo. **Frontend build
  (follow-up):** if this page grows past one dashboard, pre-compile it with
  Vite/esbuild instead of shipping raw JSX to the browser -- Babel-in-browser
  re-transpiles on every page load and adds a few hundred ms + a few CDN
  round trips that a bundled build avoids.

## Known limitations (and what replaces them in production)

| Limitation in this MVP | What to do instead |
|---|---|
| Conversations/tickets/metrics/traces live in an in-process dict or ring buffer | Postgres for tickets, Redis (or Postgres) for the metrics window and trace store. Every service already goes through `TicketService`/`MetricsAggregator`/`TraceStore`, so this is a one-file swap per store, not a rewrite. |
| Single uvicorn worker | Required while state is in-memory (see above). Once state moves out-of-process, raise `--workers` and run behind a load balancer. |
| Mock CRM (`mock_crm.json`), served via an in-process MCP server | Point the same MCP tool names (`get_crm_account`, `get_crm_order`) at a real Salesforce/Zendesk/Shopify-backed MCP server, or a remote one over HTTP/SSE instead of in-memory transport. Agents call MCP tools by name -- they never touch the JSON file or the transport directly, so this is a change to `app/mcp/server.py`/`client.py` only. |
| Escalation policy lives in `.env` (`HARD_ESCALATION_KEYWORDS`), fetched via MCP | Move policy ownership to a real Support Ops-maintained service behind the same `get_escalation_policy` MCP tool -- the escalation agent's code doesn't change. |
| No auth on the API | Add an auth dependency (API key, OAuth, or session cookie depending on who's calling) in front of `/api/chat` before this is internet-facing. |
| No TLS termination in the container | Terminate TLS at your ingress/load balancer; the container is plain HTTP by design (see `security.transport` in the metrics summary). |
| Escalation keyword list is a flat string match | Fine for a demo; a real deployment should use a moderation/classification model for the sensitive-topic check, with the keyword list as a fast first-pass filter, not the only line of defense. |
| Flow dashboard has no auth | It exposes operational metadata, not secrets, but it's still meant for an internal network / VPN, not the public internet. |
| Trace waterfall only shows the last ~200 turns, resets on restart | Same trade-off as the ticket store -- fine for a live demo, persist to Postgres/ship 100% to LangSmith for anything that needs trace history to survive a deploy. |
