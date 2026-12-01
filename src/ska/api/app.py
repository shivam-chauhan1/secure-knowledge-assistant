"""Ask_API: FastAPI app serving ``POST /ask`` and ``GET /health``.

Layers (outermost first): ``AuthMiddleware`` (authenticates, adds the request-id
header, writes the one client Audit_Entry), ``ReadinessGate`` (fixed 503 until
the Index is loaded), then the FastAPI app. The Team always comes from the
RequestContext the middleware bound to the request scope, never from the body.

Every error body is a constant from ``ska.constants``; the 422 body names only
the invalid field. The Agent runs from a fresh state per request (the graph has
no checkpointer), so no history carries over (Requirement 19.8).
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Annotated, Any, Awaitable, Callable

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import APIKeyHeader
from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ska.agent.graph import run_agent
from ska.agent.llm import build_chat_model
from ska.agent.nodes import AgentDeps
from ska.auth.middleware import AUDIT_KEY, CONTEXT_KEY, AuditDetails, AuthMiddleware
from ska.constants import (
    INTERNAL_ERROR_BODY,
    INTERNAL_ERROR_BODY_BYTES,
    INTERNAL_ERROR_STATUS,
    NOT_READY_BODY,
    NOT_READY_STATUS,
    REFUSED_BODY_BYTES,
    TIMEOUT_BODY,
    TIMEOUT_BODY_BYTES,
    TIMEOUT_STATUS,
    UNAUTHORIZED_BODY,
    UNAUTHORIZED_STATUS,
    UNAVAILABLE_BODY,
    UNAVAILABLE_BODY_BYTES,
    UNAVAILABLE_STATUS,
    _dumps,
)
from ska.errors import LLMUnavailableError
from ska.model import Outcome
from ska.service.bootstrap import ReadinessGate, ServiceState, health_status

_log = logging.getLogger("ska.api.app")

ASK_PATH = "/ask"
HEALTH_PATH = "/health"
API_KEY_HEADER_NAME = "X-API-Key"
QUESTION_MAX_CHARS = 2000
INVALID_REQUEST_STATUS = 422
_FIELD_NAME_MAX = 100

_api_key_scheme = APIKeyHeader(
    name=API_KEY_HEADER_NAME,
    scheme_name="ApiKeyAuth",
    description="API key issued by the Key_Manager; the only accepted location.",
    auto_error=False,  # the middleware has already authenticated the call
)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=QUESTION_MAX_CHARS),
    ] = Field(description="The question, 1 to 2,000 characters after trimming whitespace.")


class CitationModel(BaseModel):
    doc_id: str
    title: str
    version: str
    section_id: str
    heading: str
    section_number: str | None
    parent_chapter_heading: str | None
    label: str


class AskResponse(BaseModel):
    answer: str
    citations: list[CitationModel]
    refused: bool


class ErrorResponse(BaseModel):
    error: str
    message: str


class NotReadyResponse(BaseModel):
    status: str
    message: str


class ValidationErrorResponse(BaseModel):
    error: str
    message: str
    fields: list[str]


class HealthResponse(BaseModel):
    status: str


_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {"model": AskResponse, "description": "Answer with citations, or the fixed refusal."},
    UNAUTHORIZED_STATUS: {
        "model": ErrorResponse,
        "description": "Authentication failed.",
        "content": {"application/json": {"example": UNAUTHORIZED_BODY}},
    },
    INVALID_REQUEST_STATUS: {
        "model": ValidationErrorResponse,
        "description": "Invalid request body; names the invalid field.",
    },
    INTERNAL_ERROR_STATUS: {
        "model": ErrorResponse,
        "description": "Unexpected error (fixed generic body).",
        "content": {"application/json": {"example": INTERNAL_ERROR_BODY}},
    },
    UNAVAILABLE_STATUS: {
        "model": ErrorResponse,
        "description": "The language model is unavailable, or the service is not ready.",
        "content": {"application/json": {"examples": {
            "llm_unavailable": {"value": UNAVAILABLE_BODY},
            "not_ready": {"value": NOT_READY_BODY},
        }}},
    },
    TIMEOUT_STATUS: {
        "model": ErrorResponse,
        "description": "The Agent did not finish within the Request_Timeout.",
        "content": {"application/json": {"example": TIMEOUT_BODY}},
    },
}


def _json(status: int, body: bytes) -> Response:
    return Response(content=body, status_code=status, media_type="application/json")


def _field_names(exc: RequestValidationError) -> list[str]:
    """Names of the invalid fields; ``body`` when the body as a whole is invalid."""
    names: list[str] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        if len(loc) >= 2 and loc[0] == "body" and isinstance(loc[1], str):
            name = loc[1][:_FIELD_NAME_MAX]
        else:
            name = "body"  # invalid JSON, wrong JSON type, or missing body
        if name not in names:
            names.append(name)
    return sorted(names) or ["body"]


def _is_llm_unavailable(exc: BaseException | None) -> bool:
    seen = 0
    while exc is not None and seen < 10:
        if isinstance(exc, LLMUnavailableError):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def create_app(
    state: ServiceState,
    *,
    llm: BaseChatModel | None = None,
    agent_runner: Callable[..., dict] | None = None,
) -> Callable[..., Awaitable[None]]:
    """Build the full ASGI app: AuthMiddleware(ReadinessGate(FastAPI)).

    ``llm`` and ``agent_runner`` may be injected (tests); by default the chat
    model comes from the configured provider and the runner is ``run_agent``.
    """
    chat_model = llm if llm is not None else build_chat_model(state.config)
    runner = agent_runner or run_agent

    api = FastAPI(
        title="Secure Knowledge Assistant API",
        description="Answers questions with citations from the documents the API key may see.",
        docs_url="/docs",
        openapi_url="/openapi.json",
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
    )

    @api.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> Response:
        names = _field_names(exc)
        details: AuditDetails | None = request.scope.get(AUDIT_KEY)
        if details is not None:
            details.tool = ASK_PATH
            details.outcome = Outcome.INVALID_REQUEST.value
        body = {
            "error": "invalid_request",
            "message": "Invalid field: " + ", ".join(names),
            "fields": names,
        }
        return _json(INVALID_REQUEST_STATUS, _dumps(body).encode("utf-8"))

    @api.post(
        ASK_PATH,
        response_model=None,
        responses=_RESPONSES,
        summary="Ask a question",
        dependencies=[Depends(_api_key_scheme)],
    )
    async def ask(request: Request, body: AskRequest) -> Response:
        details: AuditDetails = request.scope.get(AUDIT_KEY) or AuditDetails()
        details.tool = ASK_PATH
        details.query = body.question
        ctx = request.scope.get(CONTEXT_KEY)
        if ctx is None or state.retriever is None:  # unreachable behind the middleware and gate
            details.outcome = Outcome.ERROR.value
            return _json(INTERNAL_ERROR_STATUS, INTERNAL_ERROR_BODY_BYTES)
        deps = AgentDeps(
            llm=chat_model,
            retriever=state.retriever,
            request_id=ctx.request_id,
            audit=state.audit_logger,
            key_name=ctx.key_name,
            top_k=state.config.top_k,
        )
        try:
            final = await asyncio.wait_for(
                asyncio.to_thread(runner, deps, body.question, ctx.team),
                timeout=state.config.request_timeout_s,
            )
        except asyncio.TimeoutError:
            details.outcome = Outcome.TIMEOUT.value
            return _json(TIMEOUT_STATUS, TIMEOUT_BODY_BYTES)
        except Exception as exc:
            if _is_llm_unavailable(exc):
                details.outcome = Outcome.UNAVAILABLE.value
                return _json(UNAVAILABLE_STATUS, UNAVAILABLE_BODY_BYTES)
            _log.error("unexpected error while answering a question")
            details.outcome = Outcome.ERROR.value
            return _json(INTERNAL_ERROR_STATUS, INTERNAL_ERROR_BODY_BYTES)

        citations = list(final.get("citations") or [])
        if final.get("refused", True) or not citations or not final.get("answer"):
            details.outcome = Outcome.REFUSED.value
            details.num_results = 0
            details.result_refs = ()
            return _json(200, REFUSED_BODY_BYTES)
        details.outcome = Outcome.ANSWERED.value
        details.num_results = len(citations)
        details.result_refs = tuple((c.doc_id, c.section_id) for c in citations)
        payload = {
            "answer": final["answer"],
            "citations": [dataclasses.asdict(c) for c in citations],
            "refused": False,
        }
        return _json(200, _dumps(payload).encode("utf-8"))

    @api.get(
        HEALTH_PATH,
        response_model=None,
        responses={200: {"model": HealthResponse}, NOT_READY_STATUS: {"model": NotReadyResponse}},
        summary="Readiness",
    )
    async def health() -> Response:
        status, body = health_status(state)
        return _json(status, body)

    gate = ReadinessGate(api, state)
    return AuthMiddleware(gate, state.authenticator, state.audit_logger)


__all__ = ["create_app", "AskRequest", "AskResponse", "ASK_PATH"]
