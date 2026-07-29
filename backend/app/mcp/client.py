"""
MCP client used by agents to call tools exposed by app/mcp/server.py.

Transport: **in-process, in-memory MCP streams** (`mcp.shared.memory`)
rather than a spawned stdio subprocess. This still speaks the real MCP
client/server protocol (`ClientSession` <-> `mcp.server.Server`, full
initialize/list_tools/call_tool handshake) -- nothing about tool
registration or the protocol itself is faked. What changes vs. a subprocess
deployment is only the wire: messages travel over `anyio` memory streams in
the same process instead of over stdio pipes to a child process.

Why not a subprocess: a real stdio MCP server assumes stdout is
*exclusively* the JSON-RPC channel. Any incidental print/log line written
to stdout by a library the server imports corrupts the stream and hangs the
client waiting on a response that will never parse -- a real footgun in a
service that already does structured JSON logging to stdout (see
app/observability.py). `app/mcp/server.py` is still fully runnable
standalone via `python -m app.mcp.server` (real stdio transport, e.g. for a
separate MCP Inspector session, or a future standalone deployment) -- this
client just doesn't use that path internally. Swapping to a remote MCP
server later means changing this one module, not any agent.

This app is async end-to-end (FastAPI route handlers, httpx.AsyncClient in
llm_provider.py), so unlike a sync context this client exposes only an
`async def call_tool(...)` -- there's no need for a blocking wrapper, and
adding one would risk the classic "asyncio.run() inside a running event
loop" crash if ever called from a request handler.
"""
from __future__ import annotations

import json
import re
from typing import Any

import anyio
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from app.mcp.server import mcp as fastmcp_app
from app.tracing import get_tracer

_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+")


def _redact_for_trace(arguments: dict[str, Any]) -> dict[str, Any]:
    """The rest of this app never writes customer email into logs or
    LangSmith traces (see docs/RUNBOOK.md's data & privacy notes) -- the MCP
    tool call arguments are the one place that guarantee could quietly break,
    since `get_crm_account`/`get_crm_order` take the email as a literal
    argument. Mask it before it becomes a span input; the tool call itself
    still receives the real value."""
    redacted = dict(arguments)
    for key, value in redacted.items():
        if isinstance(value, str) and _EMAIL_RE.fullmatch(value):
            local, _, domain = value.partition("@")
            redacted[key] = f"{local[:2]}***@{domain}"
    return redacted


async def call_tool(tool_name: str, arguments: dict[str, Any]) -> Any:
    """Call an MCP tool and return its parsed JSON result.

    Traced as its own span (run_type="tool") so the observability page can
    show exactly when an agent went to a governed data source (CRM,
    escalation policy) versus reasoning purely from the LLM.
    """
    tracer = get_tracer()
    with tracer.span(
        name=f"mcp_tool:{tool_name}",
        run_type="tool",
        inputs=_redact_for_trace(arguments),
        metadata={"tool": tool_name, "transport": "in-memory"},
    ) as span:
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            client_read, client_write = client_streams
            server_read, server_write = server_streams

            async with anyio.create_task_group() as tg:
                tg.start_soon(
                    lambda: fastmcp_app._mcp_server.run(
                        server_read,
                        server_write,
                        fastmcp_app._mcp_server.create_initialization_options(),
                    )
                )
                async with ClientSession(client_read, client_write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, arguments=arguments)
                tg.cancel_scope.cancel()

        text_parts = [c.text for c in result.content if hasattr(c, "text")]
        payload = text_parts[0] if text_parts else "{}"
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            parsed = payload
        span.set_outputs({"result": parsed if isinstance(parsed, (dict, list)) else str(parsed)[:500]})
        return parsed
