"""MCP_Server ASGI app: three tools over streamable HTTP, wrapped by the auth layer.

Layers (outermost first): ``AuthMiddleware`` (authenticates every HTTP request
and writes the one audit entry), ``ReadinessGate`` (503 until the Index is
loaded), then a small router that serves ``/health`` and sends everything else to
the SDK's ``streamable_http_app()``.

The SDK runs in stateless, JSON-response mode: each POST is answered with one
JSON body (no SSE stream), which the middleware can hold until the audit entry
is written, and no Team is ever stored on a transport session. The Team always
comes from the request scope (``ska.context``) set by the middleware.

Tool arguments are validated by ``ska.mcp.tools`` (errors name the argument and
do not depend on the Corpus), so ``call_tool`` is overridden to bypass the SDK's
own argument validation. The published JSON schemas are strict and hand-written.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, MutableMapping

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import CallToolResult, TextContent

from ska.auth.middleware import AUDIT_KEY, CONTEXT_KEY, AuditDetails, AuthMiddleware
from ska.constants import MCP_TOOL_ERROR_RESULT, _dumps
from ska.mcp.tools import (
    GET_DOCUMENT_SECTION,
    LIST_SOURCES,
    SEARCH_KNOWLEDGE,
    TOOL_NAMES,
    ToolResult,
    call_tool as run_tool,
)
from ska.model import Outcome
from ska.service.bootstrap import ReadinessGate, ServiceState, health_app

_log = logging.getLogger("ska.mcp.server")

MCP_PATH = "/mcp"
HEALTH_PATH = "/health"
_AUDIT_FIELD_MAX = 1000

_CITE = (
    " Cite the document title and Section (heading) of every passage you use. "
    'If the result is the Not_Found_Response (found is false), answer "I don\'t know" '
    "and do not guess."
)

TOOL_DESCRIPTIONS = {
    SEARCH_KNOWLEDGE: (
        "Search the internal knowledge base that the calling API key may see and return the "
        "most relevant passages with title, version, Section and Citation_Label." + _CITE
    ),
    GET_DOCUMENT_SECTION: (
        "Return the full text of one Section of a document by doc_id and section_id "
        "(a Section number is also accepted as section_id)." + _CITE
    ),
    LIST_SOURCES: (
        "List the documents (current versions) that the calling API key may see, "
        "ordered by title." + _CITE
    ),
}

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    SEARCH_KNOWLEDGE: {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": 1000,
                "description": "The search query (1 to 1,000 characters after trimming).",
            },
            "top_k": {
                "type": "integer",
                "minimum": 1,
                "maximum": 20,
                "default": 5,
                "description": "Number of passages to return (1 to 20, default 5).",
            },
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    GET_DOCUMENT_SECTION: {
        "type": "object",
        "properties": {
            "doc_id": {"type": "string", "minLength": 1, "maxLength": 200},
            "section_id": {"type": "string", "minLength": 1, "maxLength": 200},
        },
        "required": ["doc_id", "section_id"],
        "additionalProperties": False,
    },
    LIST_SOURCES: {"type": "object", "properties": {}, "additionalProperties": False},
}


# Stubs only give the SDK a registration; calls never reach them (call_tool is overridden).
def _search_knowledge(query: str, top_k: int = 5) -> str:  # pragma: no cover
    raise NotImplementedError


def _get_document_section(doc_id: str, section_id: str) -> str:  # pragma: no cover
    raise NotImplementedError


def _list_sources() -> str:  # pragma: no cover
    raise NotImplementedError


_STUBS = {
    SEARCH_KNOWLEDGE: _search_knowledge,
    GET_DOCUMENT_SECTION: _get_document_section,
    LIST_SOURCES: _list_sources,
}


def _to_call_result(result: ToolResult) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=_dumps(result.payload))],
        is_error=result.is_error,
    )


def _generic_error(details: AuditDetails | None, name: Any, outcome: Outcome) -> CallToolResult:
    if details is not None:
        details.tool = str(name)[:_AUDIT_FIELD_MAX]
        details.outcome = outcome.value
        details.num_results = 0
        details.result_refs = ()
    return _to_call_result(ToolResult(dict(MCP_TOOL_ERROR_RESULT), True, outcome.value))


def _scope_of(context: Any) -> MutableMapping[str, Any] | None:
    request = getattr(getattr(context, "request_context", None), "request", None)
    return getattr(request, "scope", None)


class SkaMCPServer(MCPServer):
    """MCPServer whose tool calls run ``ska.mcp.tools.call_tool`` for the caller's Team."""

    def __init__(self, state: ServiceState) -> None:
        super().__init__(
            "secure-knowledge-assistant",
            instructions=(
                "Search the company knowledge base. Cite the document title and Section for "
                'every fact, and answer "I don\'t know" when a tool reports nothing found.'
            ),
            middleware=[self._audit_method],
        )
        self._state = state
        for name in TOOL_NAMES:
            self.add_tool(_STUBS[name], name=name, description=TOOL_DESCRIPTIONS[name],
                          structured_output=False)
            tool = self._tool_manager.get_tool(name)
            tool.parameters = TOOL_SCHEMAS[name]

    @staticmethod
    async def _audit_method(ctx: Any, call_next: Callable[[Any], Awaitable[Any]]) -> Any:
        """Record the MCP method name for calls that are not tool calls."""
        scope = getattr(ctx.request, "scope", None)
        details = scope.get(AUDIT_KEY) if scope is not None else None
        if details is not None and ctx.method != "tools/call":
            details.tool = str(ctx.method)[:_AUDIT_FIELD_MAX]
        return await call_next(ctx)

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> CallToolResult:  # type: ignore[override]
        scope = _scope_of(context)
        details: AuditDetails | None = scope.get(AUDIT_KEY) if scope is not None else None
        request_ctx = scope.get(CONTEXT_KEY) if scope is not None else None
        state = self._state
        if request_ctx is None or state.index is None or state.retriever is None:
            return _generic_error(details, name, Outcome.ERROR)
        index, retriever = state.index, state.retriever
        team = request_ctx.team  # from the authenticated request, never from a session
        call_details = details if details is not None else AuditDetails()
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    run_tool,
                    name,
                    arguments,
                    team=team,
                    index=index,
                    retriever=retriever,
                    details=call_details,
                ),
                timeout=state.config.mcp_call_timeout_s,
            )
        except asyncio.TimeoutError:
            return _generic_error(details, name, Outcome.TIMEOUT)
        except Exception:
            _log.error("tool call failed unexpectedly")
            return _generic_error(details, name, Outcome.ERROR)
        return _to_call_result(result)


class _Router:
    """Serve ``/health`` itself; hand everything else (and lifespan) to the MCP app."""

    def __init__(self, state: ServiceState, mcp_app: Callable[..., Awaitable[None]]) -> None:
        self._state = state
        self._mcp_app = mcp_app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope.get("path") == HEALTH_PATH:
            await health_app(self._state, scope, receive, send)
            return
        await self._mcp_app(scope, receive, send)


def create_app(state: ServiceState) -> Callable[..., Awaitable[None]]:
    """Build the full ASGI app: AuthMiddleware(ReadinessGate(router))."""
    server = SkaMCPServer(state)
    mcp_app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,
        # The API_Key check is the access control; the Host header is a service name in Docker.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    gate = ReadinessGate(_Router(state, mcp_app), state)
    return AuthMiddleware(gate, state.authenticator, state.audit_logger)


__all__ = ["SkaMCPServer", "create_app", "TOOL_DESCRIPTIONS", "TOOL_SCHEMAS", "MCP_PATH"]
