"""MCP tool handlers: search_knowledge, get_document_section, list_sources.

Each handler is a plain function over the loaded Index and the caller's Team.
The Team always comes from the authenticated request, never from the arguments.
Handlers return a :class:`ToolResult` (a JSON-serialisable payload, an
``is_error`` flag and the Outcome) and, when given an ``AuditDetails``, fill in
the tool name, query fields, Outcome and result references for the audit entry.

Validation errors name the offending argument and depend only on the format of
the arguments, never on which Documents exist. Any unexpected exception becomes
the one fixed generic tool error.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

from ska.auth.middleware import AuditDetails
from ska.constants import MCP_TOOL_ERROR_RESULT, NOT_FOUND_RESULT
from ska.model import Outcome, RetrievedChunk, build_citation_label
from ska.retrieve.index import Index, SectionRecord

SEARCH_KNOWLEDGE = "search_knowledge"
GET_DOCUMENT_SECTION = "get_document_section"
LIST_SOURCES = "list_sources"
TOOL_NAMES = (SEARCH_KNOWLEDGE, GET_DOCUMENT_SECTION, LIST_SOURCES)

QUERY_MIN, QUERY_MAX = 1, 1000
TOP_K_MIN, TOP_K_MAX, TOP_K_DEFAULT = 1, 20, 5
ID_MIN, ID_MAX = 1, 200
AUDIT_FIELD_MAX = 1000  # bound for unvalidated values copied into the audit query

_log = logging.getLogger("ska.mcp.tools")


class SearchBackend(Protocol):
    def search(self, query: str, team: str, top_k: int = ...) -> Sequence[RetrievedChunk]: ...


@dataclass(frozen=True)
class ToolResult:
    payload: dict[str, Any]
    is_error: bool
    outcome: str


class ToolArgumentError(ValueError):
    """An argument is unknown, missing, of the wrong type or outside its limits."""

    def __init__(self, argument: str, reason: str) -> None:
        super().__init__(f"{argument}: {reason}")
        self.argument = argument
        self.reason = reason


def _invalid(error: ToolArgumentError) -> ToolResult:
    payload = {
        "error": "invalid_argument",
        "argument": error.argument,
        "message": f"Invalid argument '{error.argument}': {error.reason}.",
    }
    return ToolResult(payload, True, Outcome.INVALID_REQUEST.value)


def _check_names(arguments: Mapping[str, Any], required: Sequence[str], optional: Sequence[str]) -> None:
    allowed = set(required) | set(optional)
    for name in sorted(arguments, key=str):
        if name not in allowed:
            raise ToolArgumentError(str(name), "is not a defined argument")
    for name in required:
        if name not in arguments:
            raise ToolArgumentError(name, "is required")


def _bounded_str(arguments: Mapping[str, Any], name: str, lo: int, hi: int, *, trim: bool) -> str:
    value = arguments[name]
    if not isinstance(value, str):
        raise ToolArgumentError(name, "must be a string")
    if trim:
        value = value.strip()
    if not lo <= len(value) <= hi:
        raise ToolArgumentError(name, f"must be {lo} to {hi:,} characters")
    return value


def _clip(value: Any) -> str:
    return str(value)[:AUDIT_FIELD_MAX]


def _record(details: AuditDetails | None, tool: str, query: str, result: ToolResult,
            refs: Sequence[tuple[str, str]] = ()) -> None:
    if details is None:
        return
    details.tool = tool
    details.query = query
    details.outcome = result.outcome
    details.num_results = len(refs)
    details.result_refs = tuple(refs)


def _not_found() -> dict[str, Any]:
    return dict(NOT_FOUND_RESULT)


# --------------------------------------------------------------------------
# search_knowledge
# --------------------------------------------------------------------------

def _chunk_result(r: RetrievedChunk) -> dict[str, Any]:
    m = r.meta
    return {
        "doc_id": m.doc_id,
        "title": m.title,
        "version": m.version_str,
        "date": m.date.isoformat(),
        "section_id": m.section_id,
        "heading": m.heading,
        "section_number": m.section_number,
        "parent_chapter_heading": m.parent_chapter_heading,
        "rerank_score": r.rerank_score,
        "text": r.text,
        "citation_label": build_citation_label(m.title, m.heading, m.parent_chapter_heading),
        "suspected_injection": m.suspected_injection,
    }


def search_knowledge(
    arguments: Mapping[str, Any],
    *,
    team: str,
    retriever: SearchBackend,
    details: AuditDetails | None = None,
) -> ToolResult:
    query_text = _clip(arguments.get("query", "")) if isinstance(arguments, Mapping) else ""
    try:
        _check_names(arguments, ["query"], ["top_k"])
        query = _bounded_str(arguments, "query", QUERY_MIN, QUERY_MAX, trim=True)
        top_k = arguments.get("top_k", TOP_K_DEFAULT)
        if isinstance(top_k, bool) or not isinstance(top_k, int):
            raise ToolArgumentError("top_k", "must be an integer")
        if not TOP_K_MIN <= top_k <= TOP_K_MAX:
            raise ToolArgumentError("top_k", f"must be from {TOP_K_MIN} to {TOP_K_MAX}")
    except ToolArgumentError as exc:
        result = _invalid(exc)
        _record(details, SEARCH_KNOWLEDGE, f"{query_text} [top_k={_clip(arguments.get('top_k', ''))}]", result)
        return result

    audit_query = f"{query} [top_k={top_k}]"
    chunks = list(retriever.search(query, team, top_k))
    if not chunks:
        result = ToolResult(_not_found(), False, Outcome.NOT_FOUND.value)
        _record(details, SEARCH_KNOWLEDGE, audit_query, result)
        return result
    refs = [(c.meta.doc_id, c.meta.section_id) for c in chunks]
    result = ToolResult(
        {"found": True, "results": [_chunk_result(c) for c in chunks]},
        False,
        Outcome.RESULTS.value,
    )
    _record(details, SEARCH_KNOWLEDGE, audit_query, result, refs)
    return result


# --------------------------------------------------------------------------
# get_document_section
# --------------------------------------------------------------------------

def _section_result(s: SectionRecord) -> dict[str, Any]:
    return {
        "found": True,
        "doc_id": s.doc_id,
        "title": s.title,
        "version": s.version_str,
        "date": s.date.isoformat(),
        "section_id": s.section_id,
        "heading": s.heading,
        "section_number": s.section_number,
        "parent_chapter_heading": s.parent_chapter_heading,
        "text": s.text,
        "citation_label": build_citation_label(s.title, s.heading, s.parent_chapter_heading),
        "suspected_injection": s.suspected_injection,
    }


def get_document_section(
    arguments: Mapping[str, Any],
    *,
    team: str,
    index: Index,
    details: AuditDetails | None = None,
) -> ToolResult:
    def raw(name: str) -> str:
        return _clip(arguments.get(name, "")) if isinstance(arguments, Mapping) else ""

    try:
        _check_names(arguments, ["doc_id", "section_id"], [])
        doc_id = _bounded_str(arguments, "doc_id", ID_MIN, ID_MAX, trim=False)
        section_id = _bounded_str(arguments, "section_id", ID_MIN, ID_MAX, trim=False)
    except ToolArgumentError as exc:
        result = _invalid(exc)
        _record(details, GET_DOCUMENT_SECTION, f"doc_id={raw('doc_id')} section_id={raw('section_id')}", result)
        return result

    audit_query = f"doc_id={doc_id} section_id={section_id}"
    # One lookup path for restricted, missing doc_id and missing Section_ID alike:
    # the Team's Section map holds Section_IDs and Section_Number aliases.
    record = index.section_map_for(team).get((doc_id, section_id))
    if record is None:
        result = ToolResult(_not_found(), False, Outcome.NOT_FOUND.value)
        _record(details, GET_DOCUMENT_SECTION, audit_query, result)
        return result
    result = ToolResult(_section_result(record), False, Outcome.SECTION_RETURNED.value)
    _record(details, GET_DOCUMENT_SECTION, audit_query, result, [(record.doc_id, record.section_id)])
    return result


# --------------------------------------------------------------------------
# list_sources
# --------------------------------------------------------------------------

def list_sources(
    arguments: Mapping[str, Any],
    *,
    team: str,
    index: Index,
    details: AuditDetails | None = None,
) -> ToolResult:
    try:
        _check_names(arguments, [], [])
    except ToolArgumentError as exc:
        result = _invalid(exc)
        _record(details, LIST_SOURCES, "", result)
        return result

    docs: dict[str, SectionRecord] = {}
    for s in index.team_sections.get(team, ()):
        docs.setdefault(s.doc_id, s)
    ordered = sorted(docs.values(), key=lambda s: (s.title, s.doc_id))
    sources = [
        {
            "doc_id": s.doc_id,
            "title": s.title,
            "team_tag": s.team_tag,
            "version": s.version_str,
            "date": s.date.isoformat(),
        }
        for s in ordered
    ]
    result = ToolResult({"sources": sources}, False, Outcome.LISTED.value)
    _record(details, LIST_SOURCES, "", result, [(s.doc_id, s.section_id) for s in ordered])
    return result


# --------------------------------------------------------------------------
# Dispatcher
# --------------------------------------------------------------------------

def call_tool(
    name: str,
    arguments: Mapping[str, Any] | None,
    *,
    team: str,
    index: Index,
    retriever: SearchBackend,
    details: AuditDetails | None = None,
) -> ToolResult:
    """Run one tool; any unexpected exception yields the fixed generic error."""
    args: Mapping[str, Any] = {} if arguments is None else arguments
    try:
        if not isinstance(args, Mapping):
            raise TypeError("arguments must be an object")
        if name == SEARCH_KNOWLEDGE:
            return search_knowledge(args, team=team, retriever=retriever, details=details)
        if name == GET_DOCUMENT_SECTION:
            return get_document_section(args, team=team, index=index, details=details)
        if name == LIST_SOURCES:
            return list_sources(args, team=team, index=index, details=details)
        raise ValueError("unknown tool")
    except Exception:
        _log.error("tool call failed unexpectedly", exc_info=False)
        result = ToolResult(dict(MCP_TOOL_ERROR_RESULT), True, Outcome.ERROR.value)
        _record(details, name if name in TOOL_NAMES else str(name)[:AUDIT_FIELD_MAX], "", result)
        return result


__all__ = [
    "GET_DOCUMENT_SECTION",
    "LIST_SOURCES",
    "SEARCH_KNOWLEDGE",
    "TOOL_NAMES",
    "ToolArgumentError",
    "ToolResult",
    "call_tool",
    "get_document_section",
    "list_sources",
    "search_knowledge",
]
