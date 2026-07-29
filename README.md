# Omnichannel AI Support Agent -- MVP

A multi-agent customer support system: four coordinated agents classify
intent, ground replies in CRM data via MCP, apply an escalation policy, and
draft the reply -- with a live React dashboard showing the whole
architecture, per-agent latency/cost, and security posture.

```
Client (chat/voice) → FastAPI Gateway → Orchestrator
                                            ├─ Intent Agent (LLM)
                                            ├─ CRM Grounding Agent (MCP tool calls)
                                            ├─ Escalation Agent (MCP tool call)
                                            └─ Response Agent (LLM)
                                         → Ticket Store → Prometheus / LangSmith / Trace Store
```

See `docs/ARCHITECTURE.md` for the full data flow and design rationale.

---

## Problem Statement

Support teams need a conversational agent that can classify what a customer
wants, ground its answer in real account/order data, and know when *not* to
answer -- handing off to a human on legally sensitive topics or when it
isn't confident -- while giving support leads and engineers a way to answer
two very different questions on demand: **"why did the bot say that?"**
(explainability, per reply) and **"is this system healthy, and what is it
costing us?"** (observability, per agent, per turn, over time). A bot that
can't explain a specific reply doesn't get trusted with real customers; a
bot whose cost and latency are opaque past "average response time" doesn't
get trusted with a budget.

## Solution

Four single-purpose agents, coordinated by one orchestrator, instead of a
monolithic prompt or a single "do everything" LLM call:

| Agent | Type | What it does |
|---|---|---|
| **Intent Agent** | LLM call | Classifies the message into one of 6 intents, extracts an order ID if present, reports a confidence score |
| **CRM Grounding Agent** | MCP tool calls | Looks up the customer's account/order via `get_crm_account` / `get_crm_order` -- never touches the CRM data source directly |
| **Escalation Agent** | MCP tool call + deterministic check | Fetches the current hard-keyword list and confidence threshold via `get_escalation_policy`, then applies both checks -- auditable, not left to the model's judgment |
| **Response Agent** | LLM call (skipped on hard escalation) | Drafts a reply grounded in the CRM context, in the customer's detected language; hands off with a fixed, reviewed message instead of generating on legally/emotionally sensitive topics |

**Why MCP:** the CRM and the escalation policy are governed resources that,
in a real deployment, other teams (Support Ops, whoever owns the CRM) would
own independently of this agent codebase. Putting them behind MCP tools
(`app/mcp/server.py`) means an agent never imports the CRM adapter or reads
policy settings directly -- it calls a tool by name. Swapping the mock CRM
for a real Salesforce/Zendesk-backed MCP server later is a change to one
file, not to any agent.

**Why explicit multi-agent, not one pipeline function:** the original
two-LLM-call version threaded CRM lookups and the escalation check through
one `generate_response()` function. Splitting each concern into its own
agent means a bad reply traces to a specific, nameable cause (a CRM miss vs.
a low-quality generation vs. a policy misfire) instead of one opaque
"the pipeline was slow/wrong" -- both for a human reading the "why this
reply?" panel and for the trace waterfall on the flow dashboard.

## What's inside

| | |
|---|---|
| **Backend** | FastAPI (Python 3.12), Groq or OpenAI as the LLM provider (swap via one env var, with optional automatic failover between them) |
| **Multi-agent orchestration** | `app/agents/orchestrator.py` coordinates 4 agents per turn; every LLM/MCP call is its own trace span |
| **MCP** | `app/mcp/server.py` + `client.py` -- real MCP protocol (in-memory transport), 3 tools: CRM account/order lookup, escalation policy |
| **Frontend** | Two static pages, no build step: a chat UI (voice + text, multilingual) and a React system/data-flow + agent trace dashboard |
| **Evaluation** | A labeled dataset + harness scoring intent accuracy, escalation correctness, and LLM-as-judge response quality |
| **Observability** | Structured JSON logs, Prometheus metrics, an in-memory per-agent trace store (latency + cost waterfall), optional LangSmith tracing |
| **Explainability** | Every reply carries a trace: intent, confidence, CRM sources used (via MCP), escalation reason, model/latency/tokens/cost, and a link to the full per-agent trace |
| **Docker** | Single-container Compose setup, Python 3.12, health-checked |

## Quickstart

```bash
git clone <this repo> && cd support-agent-mvp
cp .env.example .env
# edit .env -- at minimum, set GROQ_API_KEY (get one free at console.groq.com)
# or set LLM_PROVIDER=openai and OPENAI_API_KEY instead -- either works out of the box

docker compose up --build
```

Then open:
- **http://localhost:8000** -- the chat UI. Pick a demo account from the
  dropdown so the agent has real order data to ground replies in, or leave
  it on "Guest" to see how the agent handles an unknown customer.
- **http://localhost:8000/flow.html** -- the system & data flow dashboard.
  Send a few messages on the chat page, then watch this page update live:
  the multi-agent pipeline, a per-turn agent-by-agent latency/cost
  waterfall, escalation rate, and the security/observability posture of the
  running service.

No Docker? See "Running locally, without Docker" in `docs/RUNBOOK.md`.

## Try it

- **Order status**: pick "Amara Olusanya" from the account dropdown, ask
  *"Where is order ORD-10021?"* -- grounded reply (via the CRM Grounding
  Agent's MCP calls), no escalation.
- **Escalation (confidence-based)**: type something ambiguous or off-topic
  and watch the "why this reply?" trace explain the low-confidence
  escalation, sourced from the Escalation Agent's policy check.
- **Escalation (policy-based)**: mention "lawyer" or "chargeback" -- fixed,
  reviewed handoff message, regardless of how the model would have replied;
  the Response Agent makes no LLM call at all on this path (visible as a
  skipped span in the trace waterfall).
- **Voice**: click the mic icon, say your question, watch it transcribe and
  send.
- **Multilingual**: type in Spanish, French, Japanese, etc. -- the reply
  comes back in the same language, and the trace shows the detected code.
- **Agent trace**: after any reply, click "why this reply?" then "see full
  agent-by-agent trace" to jump to the flow dashboard's waterfall for that
  exact turn -- every LLM call and MCP tool call, in order, with latency
  and cost.

## Project layout

```
support-agent-mvp/
├── backend/
│   ├── app/
│   │   ├── main.py            entrypoint: routers, CORS, static mount
│   │   ├── config.py          all env-driven settings, one place
│   │   ├── schemas.py         request/response models
│   │   ├── observability.py   structured logging + Prometheus metrics
│   │   ├── tracing.py         per-agent trace store + LangSmith bridge
│   │   ├── agents/            IntentAgent, CRMGroundingAgent, EscalationAgent,
│   │   │                      ResponseAgent, and the orchestrator coordinating them
│   │   ├── mcp/                MCP server (CRM + escalation policy tools) + client
│   │   ├── services/            LLM provider, ticket store, cost, language detect
│   │   └── routers/              chat, voice, tickets, health, metrics, observability
│   ├── tests/                 unit tests, LLM calls mocked, MCP calls run for real, no API key needed
│   ├── requirements.txt / requirements-dev.txt
│   └── Dockerfile
├── frontend/
│   ├── index.html / app.js / style.css     chat UI
│   └── flow.html / flow.jsx / flow.css     React system/data-flow + agent trace dashboard
├── eval/                       labeled dataset + evaluation harness
├── docs/
│   ├── ARCHITECTURE.md         design decisions, data flow, MCP rationale, known limitations
│   └── RUNBOOK.md              how to run, debug, rotate keys, fail over, regenerate demo data
├── docker-compose.yml
└── .env.example
```

## Configuration

Every option lives in `.env.example` with an explanation. The two you'll
actually touch for a demo:

```bash
LLM_PROVIDER=groq            # or "openai" -- both are fully supported, pick either
GROQ_API_KEY=your-key-here   # or OPENAI_API_KEY if LLM_PROVIDER=openai
```

Everything else (escalation threshold, LangSmith, fallback, CORS) has a
sensible default and is documented inline. MCP needs no configuration at
all -- the tool server runs in-process.

---

## Engineering Runbook

The essentials for running, testing, and debugging this locally. Full detail
(provider failover, key rotation, LangSmith setup, regenerating synthetic
CRM data, a symptom → cause → fix troubleshooting table) lives in
**[docs/RUNBOOK.md](docs/RUNBOOK.md)** -- this is the condensed version.

**Run it:**
```bash
cp .env.example .env && docker compose up --build     # Docker
# -- or, without Docker --
cd backend && python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

**Test it** (mocked LLM calls, real in-memory MCP calls, no API key needed):
```bash
cd backend && pip install -r requirements-dev.txt && pytest
```

**Evaluate it** (hits the real configured provider):
```bash
cd backend && python ../eval/run_eval.py
```

**Regenerate synthetic demo data** (CRM accounts/orders):
```bash
cd backend && python -m app.data.generate_mock_crm
```

**Debug a slow or wrong reply:** open the flow dashboard
(`/flow.html`), find the turn in "Recent turns", click "view ↑" to load its
full agent trace waterfall -- shows exactly which agent ran, in what order,
how long each LLM/MCP call took, and what each LLM call cost. The same data
is available as JSON at `GET /api/observability/traces/{trace_id}`.

**Health check:** `GET /healthz`. **Prometheus:** `GET /metrics`.
**Dashboard JSON feed:** `GET /api/metrics/summary`.

## Extending this

This is scoped as a demonstrable MVP, not a finished product. Before this
touches real customers, read `docs/ARCHITECTURE.md`'s "Known limitations"
table -- it lists exactly what's cut for demo purposes (in-memory state, no
auth, mock CRM behind an in-process MCP server, single worker) and what to
swap in for each, with pointers to the specific files that isolate each
swap to one place. Because the CRM and escalation policy are already behind
MCP tool boundaries, swapping either for a real, governed service is a
change to `app/mcp/server.py` only -- no agent code changes.
