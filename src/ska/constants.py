"""Fixed server-side responses.

Every body here is a constant: it contains no LLM text, Document title, doc_id,
Team, Team_Tag or reason, so each is byte-identical across causes. The request
identifier travels in a response header, never in a body.
"""

from __future__ import annotations

import json
from typing import Any


def _dumps(obj: Any) -> str:
    # Insertion order is the stable key order; no sorting, compact separators.
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


STANDARD_REFUSAL = (
    "I don't know. I could not find an answer to that question in the "
    "documents available to you."
)

REFUSED_BODY: dict[str, Any] = {
    "answer": STANDARD_REFUSAL,
    "citations": [],
    "refused": True,
}
REFUSED_BODY_JSON = _dumps(REFUSED_BODY)
REFUSED_BODY_BYTES = REFUSED_BODY_JSON.encode("utf-8")

NOT_FOUND_MESSAGE = "No matching content was found. Answer \"I don't know\"."
NOT_FOUND_RESULT: dict[str, Any] = {"found": False, "message": NOT_FOUND_MESSAGE}
NOT_FOUND_RESULT_JSON = _dumps(NOT_FOUND_RESULT)
NOT_FOUND_RESULT_BYTES = NOT_FOUND_RESULT_JSON.encode("utf-8")

UNAUTHORIZED_STATUS = 401
UNAUTHORIZED_BODY: dict[str, Any] = {"error": "unauthorized", "message": "Authentication failed."}
UNAUTHORIZED_BODY_JSON = _dumps(UNAUTHORIZED_BODY)
UNAUTHORIZED_BODY_BYTES = UNAUTHORIZED_BODY_JSON.encode("utf-8")

INTERNAL_ERROR_STATUS = 500
INTERNAL_ERROR_BODY: dict[str, Any] = {"error": "internal_error", "message": "An internal error occurred."}
INTERNAL_ERROR_BODY_JSON = _dumps(INTERNAL_ERROR_BODY)
INTERNAL_ERROR_BODY_BYTES = INTERNAL_ERROR_BODY_JSON.encode("utf-8")

UNAVAILABLE_STATUS = 503
UNAVAILABLE_BODY: dict[str, Any] = {
    "error": "service_unavailable",
    "message": "The service is temporarily unavailable.",
}
UNAVAILABLE_BODY_JSON = _dumps(UNAVAILABLE_BODY)
UNAVAILABLE_BODY_BYTES = UNAVAILABLE_BODY_JSON.encode("utf-8")

TIMEOUT_STATUS = 504
TIMEOUT_BODY: dict[str, Any] = {"error": "timeout", "message": "The request timed out."}
TIMEOUT_BODY_JSON = _dumps(TIMEOUT_BODY)
TIMEOUT_BODY_BYTES = TIMEOUT_BODY_JSON.encode("utf-8")

# No complete Index loaded yet (503). Distinct from the provider-error body.
NOT_READY_STATUS = 503
NOT_READY_BODY: dict[str, Any] = {"status": "not_ready", "message": "The service is not ready."}
NOT_READY_BODY_JSON = _dumps(NOT_READY_BODY)
NOT_READY_BODY_BYTES = NOT_READY_BODY_JSON.encode("utf-8")

# Fixed result for any unexpected MCP tool failure (no stack trace, text or config).
MCP_TOOL_ERROR_MESSAGE = "The tool call failed. Please try again later."
MCP_TOOL_ERROR_RESULT: dict[str, Any] = {"error": "tool_error", "message": MCP_TOOL_ERROR_MESSAGE}
MCP_TOOL_ERROR_RESULT_JSON = _dumps(MCP_TOOL_ERROR_RESULT)
