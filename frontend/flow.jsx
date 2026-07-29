/*
 * System & data flow dashboard.
 *
 * Polls two endpoints:
 *   - GET /api/metrics/summary          rolling totals, security posture, recent turns
 *   - GET /api/observability/system-flow the static multi-agent + MCP architecture graph
 *   - GET /api/observability/traces[/id] per-turn agent trace (latency + cost waterfall)
 *
 * All interpretation (is this latency high? is cost trending up?) happens
 * here in the view, not in the API, so the API stays a stable contract even
 * as this dashboard evolves.
 */
const { useState, useEffect, useRef, useCallback } = React;

const NODE_KIND_CLASS = {
  client: "node",
  service: "node",
  orchestrator: "node orchestrator",
  agent: "node llm",
  mcp: "node mcp",
  llm: "node llm-provider",
  datastore: "node store",
  observability: "node observability",
};

const NODE_KIND_LABEL = {
  client: "edge device",
  service: "api",
  orchestrator: "orchestrator",
  agent: "agent",
  mcp: "mcp tool server",
  llm: "llm provider",
  datastore: "state",
  observability: "tracing",
};

function Edge({ label }) {
  return (
    <div className="edge" title={label}>
      <svg viewBox="0 0 34 12" preserveAspectRatio="none">
        <line x1="0" y1="6" x2="34" y2="6" />
      </svg>
    </div>
  );
}

// The system-flow graph from the API is a general node/edge list (fit for a
// real graph layout library); this dashboard renders it as a linear agent
// pipeline instead, since that's the shape people actually reason about
// when debugging "why was this turn slow" -- so we pick a fixed, sensible
// reading order rather than doing real graph layout for a handful of nodes.
const PIPELINE_ORDER = [
  "client", "gateway", "orchestrator", "intent_agent", "crm_agent",
  "escalation_agent", "response_agent", "mcp_server", "llm_provider",
];

function AgentPipeline({ graph }) {
  if (!graph) return null;
  const nodeById = Object.fromEntries(graph.nodes.map((n) => [n.id, n]));
  const ordered = PIPELINE_ORDER.map((id) => nodeById[id]).filter(Boolean);

  return (
    <div className="panel">
      <h2>Multi-agent pipeline (MCP-grounded)</h2>
      <div className="pipeline">
        {ordered.map((node, i) => (
          <React.Fragment key={node.id}>
            <div className={NODE_KIND_CLASS[node.type] || "node"}>
              <div className="name">{node.label}</div>
              <div className="kind">{NODE_KIND_LABEL[node.type] || node.type}</div>
            </div>
            {i < ordered.length - 1 && <Edge label="" />}
          </React.Fragment>
        ))}
      </div>
      <p style={{ color: "var(--text-dim)", fontSize: 12.5, marginTop: 14, marginBottom: 0 }}>
        Four agents coordinate one turn: Intent Agent and Response Agent each make an LLM call;
        CRM Grounding Agent and Escalation Agent call governed tools over MCP (
        <code>get_crm_account</code>, <code>get_crm_order</code>, <code>get_escalation_policy</code>) --
        no agent reads the mock CRM file or the escalation settings directly. See the trace
        waterfall below for exactly what ran on any given turn, in what order, and at what cost.
      </p>
    </div>
  );
}

const RUN_TYPE_LABEL = { llm: "LLM call", tool: "MCP tool call", chain: "orchestration" };

function LatencyWaterfall({ traces, selectedTraceId, onSelect, traceDetail }) {
  return (
    <div className="panel">
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 14 }}>
        <h2 style={{ margin: 0 }}>Agent trace waterfall</h2>
        {traces.length > 0 && (
          <select
            value={selectedTraceId || ""}
            onChange={(e) => onSelect(e.target.value)}
            style={{
              background: "var(--panel-raised)", color: "var(--text)", border: "1px solid var(--border)",
              borderRadius: 6, fontSize: 12, padding: "4px 8px", fontFamily: "var(--font-mono)",
            }}
          >
            {traces.map((t) => (
              <option key={t.trace_id} value={t.trace_id}>
                {t.trace_id} -- {t.llm_call_count} llm / {t.tool_call_count} tool -- {Math.round(t.total_latency_ms)}ms
              </option>
            ))}
          </select>
        )}
      </div>

      {!traceDetail && (
        <div className="empty-state">
          No traces yet -- send a message on the chat page, then this fills in with the exact
          agent-by-agent latency and cost breakdown for that turn.
        </div>
      )}

      {traceDetail && (
        <>
          <div className="waterfall">
            {traceDetail.spans
              .filter((s) => s.duration_ms != null)
              .sort((a, b) => a.start_ts - b.start_ts)
              .map((s) => {
                const maxMs = Math.max(...traceDetail.spans.map((x) => x.duration_ms || 0), 1);
                const widthPct = Math.max(2, (s.duration_ms / maxMs) * 100);
                return (
                  <div className="wf-row" key={s.span_id}>
                    <div className="wf-label">
                      <span className={`wf-dot wf-${s.run_type}`}></span>
                      {s.name.replace("llm_call:", "").replace("mcp_tool:", "").replace("orchestrator:", "")}
                      <span className="wf-kind">{RUN_TYPE_LABEL[s.run_type] || s.run_type}</span>
                    </div>
                    <div className="wf-bar-track">
                      <div className={`wf-bar wf-${s.run_type}`} style={{ width: `${widthPct}%` }}></div>
                    </div>
                    <div className="wf-meta">
                      {s.duration_ms}ms
                      {s.outputs?.cost_usd ? ` · $${s.outputs.cost_usd.toFixed(6)}` : ""}
                    </div>
                  </div>
                );
              })}
          </div>
          <div className="stat-grid" style={{ marginTop: 16, marginBottom: 0 }}>
            <StatCard label="Spans" value={traceDetail.summary.span_count} />
            <StatCard label="LLM calls" value={traceDetail.summary.llm_call_count} />
            <StatCard label="MCP tool calls" value={traceDetail.summary.tool_call_count} />
            <StatCard label="Trace cost" value={`$${traceDetail.summary.total_cost_usd.toFixed(6)}`} variant="cost" />
          </div>
        </>
      )}
    </div>
  );
}

function StatCard({ label, value, variant }) {
  return (
    <div className={`stat-card ${variant || ""}`}>
      <div className="label">{label}</div>
      <div className="value">{value}</div>
    </div>
  );
}

function StatGrid({ totals }) {
  return (
    <div className="stat-grid">
      <StatCard label="Requests (recent window)" value={totals.total_requests} variant="flow" />
      <StatCard label="Avg latency" value={`${totals.avg_latency_ms} ms`} />
      <StatCard label="Escalation rate" value={`${(totals.escalation_rate * 100).toFixed(1)}%`} variant="warn" />
      <StatCard label="Est. cost (window)" value={`$${totals.total_cost_usd.toFixed(4)}`} variant="cost" />
    </div>
  );
}

function SecurityPanel({ security }) {
  if (!security) return null;
  const rows = [
    ["API keys", security.api_keys],
    ["PII in logs", security.pii_in_logs],
    ["Transport", security.transport],
    ["Data retention", security.data_retention],
    ["Tool boundary (MCP)", security.tool_boundary],
    ["Prompt injection posture", security.prompt_injection_note],
  ];
  return (
    <div className="panel">
      <h2>Security posture</h2>
      <div className="security-list">
        {rows.map(([k, v]) => (
          <div className="security-item" key={k}>
            <span className="k">{k}</span>
            {v}
          </div>
        ))}
      </div>
    </div>
  );
}

function ObservabilityPanel({ observability }) {
  if (!observability) return null;
  return (
    <div className="panel">
      <h2>Observability</h2>
      <div className="security-list">
        <div className="security-item">
          <span className="k">Metrics</span>
          Prometheus counters + histograms exposed at <code>/metrics</code>{" "}
          <span className="badge on">on</span>
        </div>
        <div className="security-item">
          <span className="k">Per-agent tracing</span>
          {observability.per_agent_tracing}
        </div>
        <div className="security-item">
          <span className="k">MCP tools</span>
          {(observability.mcp_tools || []).map((t) => (
            <code key={t} style={{ marginRight: 6 }}>{t}</code>
          ))}
        </div>
        <div className="security-item">
          <span className="k">LangSmith tracing</span>
          Per-call prompt/completion/latency traces, queryable across the whole project history.{" "}
          <span className={`badge ${observability.langsmith_tracing ? "on" : "off"}`}>
            {observability.langsmith_tracing ? `on -- project "${observability.langsmith_project}"` : "off"}
          </span>
          {!observability.langsmith_tracing && (
            <div style={{ marginTop: 4, color: "var(--text-dim)", fontSize: 12 }}>
              Set LANGSMITH_TRACING=true and LANGSMITH_API_KEY to enable -- see docs/RUNBOOK.md.
              The waterfall above works either way, backed by an in-process trace store.
            </div>
          )}
        </div>
        <div className="security-item">
          <span className="k">Explainability</span>
          Every reply carries an inline trace (intent, confidence, CRM sources used via MCP,
          escalation reason) -- visible via "why this reply?" on the chat page, and the full
          per-agent breakdown is one click away here via its trace ID.
        </div>
      </div>
    </div>
  );
}

function RecentTurnsTable({ turns, onSelectTrace }) {
  return (
    <div className="panel">
      <h2>Recent turns</h2>
      {turns.length === 0 ? (
        <div className="empty-state">No requests yet -- send a message on the chat page to see live data here.</div>
      ) : (
        <table className="turns">
          <thead>
            <tr>
              <th>Time</th>
              <th>Intent</th>
              <th>Confidence</th>
              <th>Provider / model</th>
              <th>Latency</th>
              <th>Tokens (in/out)</th>
              <th>Cost</th>
              <th>Escalated</th>
              <th>Trace</th>
            </tr>
          </thead>
          <tbody>
            {turns.map((t, i) => (
              <tr key={i} className={t.escalated ? "escalated" : ""}>
                <td>{new Date(t.timestamp).toLocaleTimeString()}</td>
                <td>{t.intent}</td>
                <td>{t.confidence}</td>
                <td>{t.provider}/{t.model}</td>
                <td>{t.latency_ms}ms</td>
                <td>{t.prompt_tokens ?? "-"}/{t.completion_tokens ?? "-"}</td>
                <td>${t.cost_usd.toFixed(5)}</td>
                <td>{t.escalated ? `yes (${t.escalation_reason || "n/a"})` : "no"}</td>
                <td>
                  {t.trace_id ? (
                    <button className="trace-link" onClick={() => onSelectTrace(t.trace_id)}>
                      view ↑
                    </button>
                  ) : "-"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function App() {
  const [data, setData] = useState(null);
  const [graph, setGraph] = useState(null);
  const [traces, setTraces] = useState([]);
  const [selectedTraceId, setSelectedTraceId] = useState(null);
  const [traceDetail, setTraceDetail] = useState(null);
  const [error, setError] = useState(null);
  const pollRef = useRef(null);
  const userPickedTrace = useRef(false);

  async function fetchSummary() {
    try {
      const resp = await fetch("/api/metrics/summary");
      if (!resp.ok) throw new Error(`status ${resp.status}`);
      setData(await resp.json());
      setError(null);
    } catch (err) {
      setError(String(err));
    }
  }

  async function fetchGraph() {
    try {
      const resp = await fetch("/api/observability/system-flow");
      if (resp.ok) setGraph(await resp.json());
    } catch (err) { /* non-fatal -- the rest of the dashboard still works */ }
  }

  async function fetchTraces() {
    try {
      const resp = await fetch("/api/observability/traces?limit=20");
      if (!resp.ok) return;
      const json = await resp.json();
      setTraces(json.traces);
      // Auto-follow the most recent trace unless the viewer explicitly
      // picked an older one from the dropdown or the recent-turns table.
      if (!userPickedTrace.current && json.traces.length > 0) {
        setSelectedTraceId(json.traces[0].trace_id);
      }
    } catch (err) { /* non-fatal */ }
  }

  const selectTrace = useCallback((traceId) => {
    userPickedTrace.current = true;
    setSelectedTraceId(traceId);
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const deepLinkTrace = params.get("trace");
    if (deepLinkTrace) {
      userPickedTrace.current = true;
      setSelectedTraceId(deepLinkTrace);
    }

    fetchSummary();
    fetchGraph();
    fetchTraces();
    pollRef.current = setInterval(() => {
      fetchSummary();
      fetchTraces();
    }, 3000);
    return () => clearInterval(pollRef.current);
  }, []);

  useEffect(() => {
    if (!selectedTraceId) return;
    fetch(`/api/observability/traces/${selectedTraceId}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((json) => json && setTraceDetail(json))
      .catch(() => {});
  }, [selectedTraceId]);

  return (
    <div className="flow-shell">
      <div className="flow-topbar">
        <div className="brand" style={{ display: "flex", alignItems: "center", gap: 10, fontWeight: 600 }}>
          <span className="dot"></span> System &amp; Data Flow
        </div>
        <a href="/index.html">← back to chat</a>
      </div>

      {error && (
        <div className="panel" style={{ borderColor: "var(--accent-error)", color: "var(--accent-error)" }}>
          Couldn't reach /api/metrics/summary ({error}). Is the backend running?
        </div>
      )}

      {data && (
        <>
          <StatGrid totals={data.totals} />
          <AgentPipeline graph={graph} />
          <LatencyWaterfall
            traces={traces}
            selectedTraceId={selectedTraceId}
            onSelect={selectTrace}
            traceDetail={traceDetail}
          />
          <div className="panel-columns">
            <SecurityPanel security={data.security} />
            <ObservabilityPanel observability={data.observability} />
          </div>
          <RecentTurnsTable turns={data.recent_turns} onSelectTrace={selectTrace} />
        </>
      )}
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<App />);
