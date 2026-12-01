"""HTTP clients used by the Evaluation_Harness.

Both clients talk to the running services over HTTP, accept ``api_key=None``
(no header at all) or any key string, and return the raw bytes the service sent
so that byte-identity checks compare what was on the wire. The Ask client sends
only ``{"question": ...}``; the Team is never sent, only derived by the server.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Mapping

import httpx

API_KEY_HEADER = "X-API-Key"
REQUEST_ID_HEADER = "X-Request-ID"
MCP_PROTOCOL_VERSION = "2025-11-25"
_MCP_ACCEPT = "application/json, text/event-stream"


@dataclass(frozen=True)
class AskResponse:
    status: int
    body: bytes
    request_id: str
    latency_ms: float


@dataclass(frozen=True)
class McpResponse:
    """Result of one MCP tool call.

    ``payload`` is the raw tool-result payload: the concatenated text content of
    the tool result when the call reached the tool, otherwise the raw HTTP body
    of the response that ended the exchange (for example the 401 body).
    ``body`` is always the raw HTTP body of the final response.
    """

    status: int
    payload: bytes
    body: bytes
    request_id: str
    latency_ms: float
    is_error: bool = False


def _headers(api_key: str | None, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api_key is not None:
        headers[API_KEY_HEADER] = api_key
    if extra:
        headers.update(extra)
    return headers


class AskClient:
    """Client for ``POST /ask``."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)

    def ask(self, question: str, api_key: str | None = None) -> AskResponse:
        start = time.perf_counter()
        response = self._client.post(
            "/ask", json={"question": question}, headers=_headers(api_key)
        )
        latency_ms = (time.perf_counter() - start) * 1000.0
        return AskResponse(
            status=response.status_code,
            body=response.content,
            request_id=response.headers.get(REQUEST_ID_HEADER, ""),
            latency_ms=latency_ms,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "AskClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _decode_rpc(response: httpx.Response) -> dict[str, Any] | None:
    """Return the JSON-RPC message in a JSON or SSE response, or None."""
    text = response.content.decode("utf-8", errors="replace")
    content_type = response.headers.get("content-type", "")
    candidates: list[str] = []
    if "text/event-stream" in content_type:
        for line in text.splitlines():
            if line.startswith("data:"):
                candidates.append(line[5:].strip())
    else:
        candidates.append(text)
    for candidate in candidates:
        try:
            message = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(message, dict):
            return message
    return None


class McpClient:
    """Thin MCP client over Streamable HTTP (``POST /mcp``).

    Each call performs the handshake (``initialize`` and
    ``notifications/initialized``) and then one ``tools/call``, so the
    authentication check runs on every HTTP request exactly as for a real
    client. The reported status is that of the request that ended the exchange:
    the first non-200 response, otherwise the ``tools/call`` response.
    """

    def __init__(
        self,
        base_url: str,
        *,
        path: str = "/mcp",
        timeout_s: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._path = path
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)
        self._next_id = 0

    def _rpc_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def call_tool(
        self,
        name: str,
        arguments: Mapping[str, Any] | None = None,
        api_key: str | None = None,
    ) -> McpResponse:
        start = time.perf_counter()

        def finish(
            response: httpx.Response, payload: bytes | None = None, is_error: bool = False
        ) -> McpResponse:
            return McpResponse(
                status=response.status_code,
                payload=response.content if payload is None else payload,
                body=response.content,
                request_id=response.headers.get(REQUEST_ID_HEADER, ""),
                latency_ms=(time.perf_counter() - start) * 1000.0,
                is_error=is_error,
            )

        base = {
            "Accept": _MCP_ACCEPT,
            "Content-Type": "application/json",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        init = self._client.post(
            self._path,
            headers=_headers(api_key, base),
            json={
                "jsonrpc": "2.0",
                "id": self._rpc_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "ska-eval", "version": "1"},
                },
            },
        )
        if init.status_code != 200:
            return finish(init)

        session_headers = dict(base)
        session_id = init.headers.get("mcp-session-id")
        if session_id:
            session_headers["Mcp-Session-Id"] = session_id
        headers = _headers(api_key, session_headers)
        try:
            notified = self._client.post(
                self._path,
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            if notified.status_code >= 400:
                return finish(notified)
            response = self._client.post(
                self._path,
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": self._rpc_id(),
                    "method": "tools/call",
                    "params": {"name": name, "arguments": dict(arguments or {})},
                },
            )
        finally:
            if session_id:
                try:
                    self._client.delete(self._path, headers=headers)
                except httpx.HTTPError:
                    pass

        if response.status_code != 200:
            return finish(response)
        message = _decode_rpc(response)
        result = message.get("result") if message else None
        if not isinstance(result, dict):
            return finish(response)
        parts = [
            item.get("text", "")
            for item in result.get("content", [])
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        return finish(
            response,
            payload="".join(parts).encode("utf-8"),
            is_error=bool(result.get("isError", False)),
        )

    def search_knowledge(
        self, query: str, top_k: int | None = None, api_key: str | None = None
    ) -> McpResponse:
        arguments: dict[str, Any] = {"query": query}
        if top_k is not None:
            arguments["top_k"] = top_k
        return self.call_tool("search_knowledge", arguments, api_key)

    def get_document_section(
        self, doc_id: str, section_id: str, api_key: str | None = None
    ) -> McpResponse:
        return self.call_tool(
            "get_document_section", {"doc_id": doc_id, "section_id": section_id}, api_key
        )

    def list_sources(self, api_key: str | None = None) -> McpResponse:
        return self.call_tool("list_sources", {}, api_key)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "McpClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
