"""Agent nodes: route, retrieve, grade, rewrite, generate, validate, refuse.

Nodes are methods of :class:`AgentNodes`, which holds only per-request
dependencies (the Team comes from the request, never from the question). Each
node takes the state dict and returns a partial update. The refusal text always
comes from ``STANDARD_REFUSAL`` in code, never from the LLM.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, Optional, Protocol, Sequence, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel

from ska.agent import prompts
from ska.audit.logger import AuditLogger
from ska.constants import STANDARD_REFUSAL
from ska.model import AuditEntry, Citation, Outcome, RetrievedChunk

import datetime as _dt

AGENT_AUDIT_TOOL = "agent_retrieve"
AUDIT_QUERY_MAX = 1000
MAX_ATTEMPTS = 2  # first retrieval plus one rewrite
POINTER_MAX_WORDS = 30

ROUTE_NEXT_RETRIEVE = "retrieve"
ROUTE_NEXT_REFUSE = "refuse"
GRADE_NEXT_GENERATE = "generate"
GRADE_NEXT_REWRITE = "rewrite"
VALIDATE_NEXT_RESPOND = "respond"


class AgentState(TypedDict, total=False):
    question: str
    team: str
    query: str
    attempt: int
    route: str
    candidates: list[RetrievedChunk]
    relevant: list[RetrievedChunk]
    answerable: bool
    answer: str
    raw_citations: list[tuple[str, str]]
    citations: list[Citation]
    refused: bool


class SearchBackend(Protocol):
    def search(self, query: str, team: str, top_k: int = ...) -> Sequence[RetrievedChunk]: ...


@dataclass
class AgentDeps:
    llm: BaseChatModel
    retriever: SearchBackend
    request_id: str
    audit: Optional[AuditLogger] = None
    key_name: str = ""
    top_k: int = 5


_POINTER_RE = re.compile(
    r"\b(see|refer(?:s|red)? to|please refer|is covered in|are covered in|described in|"
    r"detailed in|outlined in|consult)\b",
    re.IGNORECASE,
)


def is_pointer_only(text: str) -> bool:
    """A short chunk that only points to another document and states no figures."""
    stripped = text.strip()
    if not stripped:
        return True
    if len(stripped.split()) > POINTER_MAX_WORDS:
        return False
    return bool(_POINTER_RE.search(stripped)) and not any(ch.isdigit() for ch in stripped)


def _utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


class AgentNodes:
    def __init__(self, deps: AgentDeps) -> None:
        self._d = deps

    def _ask(self, messages: list) -> dict[str, Any] | None:
        reply = self._d.llm.invoke(messages)
        return prompts.parse_json_object(reply.content)

    # ---------------------------------------------------------------- route
    def route(self, state: AgentState) -> AgentState:
        parsed = self._ask(prompts.route_messages(state["question"]))
        value = parsed.get("route") if parsed else None
        if isinstance(value, str) and value.strip().lower() == prompts.ROUTE_OUT_OF_SCOPE:
            route = prompts.ROUTE_OUT_OF_SCOPE
        else:  # valid document route or any invalid output
            route = prompts.ROUTE_DOCUMENT
        return {"route": route, "attempt": 0, "query": state["question"]}

    # ------------------------------------------------------------- retrieve
    def retrieve(self, state: AgentState) -> AgentState:
        query = state.get("query") or state["question"]
        started = time.perf_counter()
        results = list(self._d.retriever.search(query, state["team"], self._d.top_k))
        if self._d.audit is not None:
            refs = tuple((r.meta.doc_id, r.meta.section_id) for r in results)
            self._d.audit.log(
                AuditEntry(
                    timestamp=_utc_now(),
                    request_id=self._d.request_id,
                    origin="agent",
                    team=state["team"],
                    key_name=self._d.key_name,
                    tool=AGENT_AUDIT_TOOL,
                    query=query[:AUDIT_QUERY_MAX],
                    outcome=(Outcome.RESULTS if results else Outcome.NOT_FOUND).value,
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    num_results=len(results),
                    result_refs=refs,
                )
            )
        return {"candidates": results, "attempt": state.get("attempt", 0) + 1}

    # ---------------------------------------------------------------- grade
    def grade(self, state: AgentState) -> AgentState:
        candidates = state.get("candidates", [])
        gradable = [(i, c) for i, c in enumerate(candidates) if not is_pointer_only(c.text)]
        relevant_idx: set[int] = set()
        if gradable:
            parsed = self._ask(prompts.grade_messages(state["question"], [c for _, c in gradable]))
            grades = parsed.get("grades") if parsed else None
            if isinstance(grades, list):
                for entry in grades:
                    if not isinstance(entry, dict):
                        continue
                    gid, mark = entry.get("id"), entry.get("relevant")
                    if (
                        isinstance(gid, int)
                        and not isinstance(gid, bool)
                        and 1 <= gid <= len(gradable)
                        and mark is True  # anything but a real boolean true is not relevant
                    ):
                        relevant_idx.add(gradable[gid - 1][0])
        return {"relevant": [c for i, c in enumerate(candidates) if i in relevant_idx]}

    # -------------------------------------------------------------- rewrite
    def rewrite(self, state: AgentState) -> AgentState:
        parsed = self._ask(prompts.rewrite_messages(state["question"]))
        value = parsed.get("query") if parsed else None
        if isinstance(value, str) and value.strip():
            query = value.strip()[:AUDIT_QUERY_MAX]
        else:
            query = state["question"]
        return {"query": query}

    # ------------------------------------------------------------- generate
    def generate(self, state: AgentState) -> AgentState:
        relevant = state.get("relevant", [])
        parsed = self._ask(prompts.generate_messages(state["question"], relevant))
        answerable = False
        answer = ""
        refs: list[tuple[str, str]] = []
        if parsed:
            answerable = parsed.get("answerable") is True
            raw_answer = parsed.get("answer")
            answer = raw_answer.strip() if isinstance(raw_answer, str) else ""
            cites = parsed.get("citations")
            if isinstance(cites, list):
                for c in cites:
                    if isinstance(c, dict) and isinstance(c.get("doc_id"), str) and isinstance(
                        c.get("section_id"), str
                    ):
                        refs.append((c["doc_id"], c["section_id"]))
        return {"answerable": answerable, "answer": answer, "raw_citations": refs}

    # ------------------------------------------------------------- validate
    def validate(self, state: AgentState) -> AgentState:
        by_ref = {(c.meta.doc_id, c.meta.section_id): c for c in state.get("relevant", [])}
        citations: list[Citation] = []
        seen: set[tuple[str, str]] = set()
        for ref in state.get("raw_citations", []):
            chunk = by_ref.get(ref)
            if chunk is None or ref in seen:
                continue  # outside the relevant set, or duplicate
            seen.add(ref)
            citations.append(Citation.from_meta(chunk.meta))
        answer = state.get("answer", "")
        if state.get("answerable") and answer and citations:
            return {"citations": citations, "refused": False}
        return {"citations": [], "answer": "", "refused": True}

    # --------------------------------------------------------------- refuse
    def refuse(self, state: AgentState) -> AgentState:
        return {"answer": STANDARD_REFUSAL, "citations": [], "refused": True}


# ------------------------------------------------------- conditional routers
def after_route(state: AgentState) -> str:
    if state.get("route") == prompts.ROUTE_OUT_OF_SCOPE:
        return ROUTE_NEXT_REFUSE
    return ROUTE_NEXT_RETRIEVE


def after_grade(state: AgentState) -> str:
    if state.get("relevant"):
        return GRADE_NEXT_GENERATE
    if state.get("attempt", 0) < MAX_ATTEMPTS:
        return GRADE_NEXT_REWRITE
    return ROUTE_NEXT_REFUSE


def after_validate(state: AgentState) -> str:
    return ROUTE_NEXT_REFUSE if state.get("refused") else VALIDATE_NEXT_RESPOND
