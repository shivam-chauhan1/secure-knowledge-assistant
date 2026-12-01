"""Shared service bootstrap for the Ask_API and the MCP_Server.

``bootstrap`` loads everything that must exist before a service can accept a
call (config, Access_Policy, Key_Store, Audit_Logger, models, log filter) and
raises ``ConfigurationError`` on any problem so the service stops (Requirement
21.4). The Index is built and loaded afterwards by a readiness loop that never
gives up (Requirements 21.7, 21.10); until it succeeds the service is not ready.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, MutableMapping

from ska.audit.logger import AuditLogger, install_log_filter
from ska.auth.authenticator import Authenticator
from ska.auth.keystore import KeyStore
from ska.auth.middleware import AUDIT_KEY, PUBLIC_PATHS
from ska.auth.policy import AccessPolicy
from ska.config import AppConfig, load_config
from ska.constants import NOT_READY_BODY_BYTES, NOT_READY_STATUS
from ska.ingest.pipeline import ensure_index
from ska.model import Outcome
from ska.protocols import EmbedderProtocol, RerankerProtocol
from ska.retrieve.index import Index, load_index
from ska.retrieve.retriever import Retriever

_log = logging.getLogger("ska.service.bootstrap")

DEFAULT_RETRY_DELAY_S = 5.0
HEALTH_READY_BODY = b'{"status":"ready"}'
HEALTH_NOT_READY_BODY = NOT_READY_BODY_BYTES

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]


@dataclass
class ServiceState:
    """Everything a service needs, shared by the ASGI layers and handlers.

    ``retriever`` and ``index`` stay None until a complete Index is loaded;
    ``ready`` is derived from them so the two can never disagree.
    """

    config: AppConfig
    policy: AccessPolicy
    keystore: KeyStore
    audit_logger: AuditLogger
    authenticator: Authenticator
    embedder: EmbedderProtocol
    reranker: RerankerProtocol
    index: Index | None = None
    retriever: Retriever | None = None
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def ready(self) -> bool:
        return self.retriever is not None and self.index is not None

    def stop(self) -> None:
        """Ask the readiness loop to end (shutdown and tests only)."""
        self._stop.set()


def bootstrap(
    env: Mapping[str, str] | None = None,
    *,
    config: AppConfig | None = None,
    embedder: EmbedderProtocol | None = None,
    reranker: RerankerProtocol | None = None,
) -> ServiceState:
    """Build a not-yet-ready ServiceState; raises ConfigurationError on failure.

    ``config``, ``embedder`` and ``reranker`` may be injected (tests); otherwise
    they come from the environment and the offline model cache.
    """
    cfg = config if config is not None else load_config(env)
    install_log_filter()
    policy = cfg.access_policy
    keystore = KeyStore(cfg.key_store_path)
    audit_logger = AuditLogger(cfg.audit_log_path)
    if embedder is None:
        from ska.retrieve.models import Embedder

        embedder = Embedder(cfg.embedding_model, cfg.embedding_revision, cfg.threads)
    if reranker is None:
        from ska.retrieve.models import Reranker

        reranker = Reranker(
            cfg.reranker_model, cfg.reranker_revision, cfg.reranker_max_length, cfg.threads
        )
    return ServiceState(
        config=cfg,
        policy=policy,
        keystore=keystore,
        audit_logger=audit_logger,
        authenticator=Authenticator(keystore, policy),
        embedder=embedder,
        reranker=reranker,
    )


def try_load_index(state: ServiceState) -> bool:
    """One readiness attempt: ensure the Index exists, load it, publish it.

    Returns True when the service became ready. Any failure is logged without
    detail that could carry content and returns False.
    """
    try:
        ensure_index(state.config, state.embedder)
        index = load_index(state.config.index_dir, state.policy)
        retriever = Retriever(
            index,
            state.embedder,
            state.reranker,
            candidate_pool_size=state.config.candidate_pool_size,
            relevance_threshold=state.config.relevance_threshold,
        )
    except Exception as exc:
        _log.error("index not ready yet (%s); will retry", type(exc).__name__)
        return False
    state.index = index
    state.retriever = retriever  # published last: ready flips only now
    _log.info("index loaded; service is ready")
    return True


def run_readiness_loop(state: ServiceState, retry_delay_s: float = DEFAULT_RETRY_DELAY_S) -> None:
    """Retry ``try_load_index`` forever (until ready or ``state.stop()``).

    Blocking; run it in a worker thread. It never raises and never exits the
    process, so a slow build is never reported as a failure (Requirement 21.10).
    """
    while not state._stop.is_set():
        if try_load_index(state):
            return
        state._stop.wait(retry_delay_s)


async def start_readiness(
    state: ServiceState, retry_delay_s: float = DEFAULT_RETRY_DELAY_S
) -> "asyncio.Task[None]":
    """Start the readiness loop in a worker thread; keep the returned task alive."""
    return asyncio.ensure_future(asyncio.to_thread(run_readiness_loop, state, retry_delay_s))


async def _send_json(send: Send, status: int, body: bytes) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def health_status(state: ServiceState) -> tuple[int, bytes]:
    """Status and body for ``/health``: readiness only, nothing else."""
    if state.ready:
        return 200, HEALTH_READY_BODY
    return NOT_READY_STATUS, HEALTH_NOT_READY_BODY


async def health_app(state: ServiceState, scope: Scope, receive: Receive, send: Send) -> None:
    status, body = health_status(state)
    await _send_json(send, status, body)


class ReadinessGate:
    """ASGI wrapper placed *inside* the auth middleware.

    Authentication has already run, so a bad key gets 401 even while the Index
    loads (Requirement 8.1). Authenticated calls get the fixed 503 body until a
    complete Index is loaded; the audit entry records Outcome ``unavailable``.
    """

    def __init__(
        self,
        app: Callable[[Scope, Receive, Send], Awaitable[None]],
        state: ServiceState,
        public_paths: frozenset[str] = PUBLIC_PATHS,
    ) -> None:
        self.app = app
        self._state = state
        self._public = public_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") not in self._public and not self._state.ready:
            details = scope.get(AUDIT_KEY)
            if details is not None:
                details.outcome = Outcome.UNAVAILABLE.value
            await _send_json(send, NOT_READY_STATUS, NOT_READY_BODY_BYTES)
            return
        await self.app(scope, receive, send)


__all__ = [
    "ServiceState",
    "bootstrap",
    "try_load_index",
    "run_readiness_loop",
    "start_readiness",
    "health_status",
    "health_app",
    "ReadinessGate",
]
