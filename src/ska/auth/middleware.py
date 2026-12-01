"""ASGI middleware: authenticate first, bind a RequestContext, audit exactly once.

Handlers describe the call by filling the mutable ``AuditDetails`` found in
``scope["ska.audit"]``; the middleware turns it into one client Audit_Entry.
The whole response is held until that entry has been written. A response is
therefore buffered in memory (the Ask_API and MCP tools return bounded JSON).
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, MutableMapping

from ska.audit.logger import AuditLogger, AuditWriteError
from ska.auth.authenticator import Authenticator, RequestContext
from ska.constants import (
    INTERNAL_ERROR_BODY_BYTES,
    INTERNAL_ERROR_STATUS,
    UNAUTHORIZED_BODY_BYTES,
    UNAUTHORIZED_STATUS,
)
from ska.model import AuditEntry, Outcome

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]

CONTEXT_KEY = "ska.context"
AUDIT_KEY = "ska.audit"
REQUEST_ID_HEADER = b"x-request-id"
API_KEY_HEADER = b"x-api-key"
PUBLIC_PATHS = frozenset({"/health", "/openapi.json", "/docs"})
LOG_REPORT_TIMEOUT_S = 2.0

_log = logging.getLogger("ska.auth.middleware")


@dataclass
class AuditDetails:
    """Filled in by handlers; defaults describe a call that set nothing."""

    tool: str = ""
    query: str = ""
    outcome: str | None = None
    num_results: int = 0
    result_refs: tuple[tuple[str, str], ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)


def _default_outcome(status: int) -> str:
    if status >= 500:
        return Outcome.ERROR.value
    if status >= 400:
        return Outcome.INVALID_REQUEST.value
    return Outcome.RESULTS.value


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _json_start(status: int, body: bytes, request_id: str) -> tuple[dict, dict]:
    start = {
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (REQUEST_ID_HEADER, request_id.encode("ascii")),
        ],
    }
    return start, {"type": "http.response.body", "body": body}


class AuthMiddleware:
    def __init__(
        self,
        app: Callable[[Scope, Receive, Send], Awaitable[None]],
        authenticator: Authenticator,
        audit_logger: AuditLogger,
        public_paths: frozenset[str] = PUBLIC_PATHS,
    ) -> None:
        self.app = app
        self._auth = authenticator
        self._audit = audit_logger
        self._public = public_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            return

        request_id = str(uuid.uuid4())
        started = time.monotonic()

        if scope.get("path") in self._public:
            await self.app(scope, receive, _with_request_id(send, request_id))
            return

        values = [v for k, v in scope.get("headers", []) if k.lower() == API_KEY_HEADER]
        raw_key = values[0].decode("latin-1") if len(values) == 1 else None
        identity = self._auth.authenticate(raw_key)

        details = AuditDetails()
        if identity is None:
            team, key_name = "unauthenticated", ""
            details.tool = scope.get("path", "")
            details.outcome = Outcome.UNAUTHORIZED.value
            messages = list(_json_start(UNAUTHORIZED_STATUS, UNAUTHORIZED_BODY_BYTES, request_id))
            status = UNAUTHORIZED_STATUS
        else:
            team, key_name = identity.team, identity.key_name
            scope[CONTEXT_KEY] = RequestContext(request_id, team, key_name)
            scope[AUDIT_KEY] = details
            messages = []
            status = 500
            try:
                await self.app(scope, receive, _collector(messages, request_id))
                for m in messages:
                    if m["type"] == "http.response.start":
                        status = m["status"]
                        break
            except Exception:
                _log.error("unhandled error while processing a request")
                messages = list(
                    _json_start(INTERNAL_ERROR_STATUS, INTERNAL_ERROR_BODY_BYTES, request_id)
                )
                status = INTERNAL_ERROR_STATUS
                details.outcome = Outcome.ERROR.value

        entry = AuditEntry(
            timestamp=_now(),
            request_id=request_id,
            origin="client",
            team=team,
            key_name=key_name,
            tool=details.tool or scope.get("path", ""),
            query=details.query,
            outcome=details.outcome or _default_outcome(status),
            duration_ms=int((time.monotonic() - started) * 1000),
            num_results=details.num_results,
            result_refs=tuple(details.result_refs),
        )
        try:
            await asyncio.to_thread(self._audit.log, entry)
        except AuditWriteError:
            await _report_audit_failure()
            messages = list(
                _json_start(INTERNAL_ERROR_STATUS, INTERNAL_ERROR_BODY_BYTES, request_id)
            )
        for m in messages:
            await send(m)


def _report_audit_failure_sync() -> None:
    _log.error("audit log write failed")


async def _report_audit_failure() -> None:
    """Write the failure report to the application log, waiting a bounded time."""
    try:
        await asyncio.wait_for(
            asyncio.to_thread(_report_audit_failure_sync), timeout=LOG_REPORT_TIMEOUT_S
        )
    except Exception:  # timeout or logging failure: still fail the call
        pass


def _collector(messages: list, request_id: str) -> Send:
    async def collect(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != REQUEST_ID_HEADER]
            headers.append((REQUEST_ID_HEADER, request_id.encode("ascii")))
            message = {**message, "headers": headers}
        messages.append(dict(message))

    return collect


def _with_request_id(send: Send, request_id: str) -> Send:
    async def wrapped(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.start":
            headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != REQUEST_ID_HEADER]
            headers.append((REQUEST_ID_HEADER, request_id.encode("ascii")))
            message = {**message, "headers": headers}
        await send(message)

    return wrapped
