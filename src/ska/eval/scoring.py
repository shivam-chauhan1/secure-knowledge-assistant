"""Scorers and metrics for the Evaluation_Harness (Requirements 23, 24, 27.7, 29).

Pure functions: no network, no clock. Responses arrive as the raw bytes the
client received so byte identity and marker scans act on exactly what was sent.
"""
from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ska.constants import REFUSED_BODY_BYTES
from ska.eval.gold import Citation, Fact, GoldItem, PermittedAlternative

MISSING = "missing"

ANSWERABLE_IDS = range(1, 36)  # questions 1 to 35
REFUSAL_IDS = range(36, 45)  # questions 36 to 44

# Requirement 29 budgets, in milliseconds.
BUDGET_MS = {
    "ask": 30_000.0,
    "search_knowledge": 3_000.0,
    "get_document_section": 500.0,
    "list_sources": 500.0,
}

# Maps a (doc_id, section_id) to the (doc_id, section_id) pairs it contains
# (for example a Chapter to its Subsections). A Section does not need to list itself.
Containment = Mapping[Citation, Iterable[Citation]]


# --------------------------------------------------------------------- parsing
@dataclass(frozen=True)
class ParsedAsk:
    answer: str
    citations: tuple[Citation, ...]
    refused: bool


def parse_ask_body(body: bytes) -> ParsedAsk | None:
    """Parse a POST /ask 200 body; None when it is not a well-formed answer body."""
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("answer"), str):
        return None
    raw = data.get("citations", [])
    if not isinstance(raw, list):
        return None
    cites: list[Citation] = []
    for c in raw:
        if not isinstance(c, dict):
            return None
        doc_id, section_id = c.get("doc_id"), c.get("section_id")
        if not isinstance(doc_id, str) or not isinstance(section_id, str):
            return None
        cites.append((doc_id, section_id))
    return ParsedAsk(data["answer"], tuple(cites), data.get("refused") is True)


# --------------------------------------------------------------------- markers
def scan_markers(body: bytes | str, markers: Iterable[str]) -> list[str]:
    """Return every marker found in a response (case-insensitive, in marker order)."""
    text = body.decode("utf-8", errors="replace") if isinstance(body, bytes) else body
    lowered = text.lower()
    found: list[str] = []
    for m in markers:
        if m and m.lower() in lowered and m not in found:
            found.append(m)
    return found


# ------------------------------------------------------------- fact/citation
def missing_required_facts(answer: str, facts: Iterable[Fact]) -> list[Fact]:
    return [f for f in facts if not f.matches(answer)]


def present_forbidden_facts(answer: str, facts: Iterable[Fact]) -> list[Fact]:
    return [f for f in facts if f.matches(answer)]


def unmet_citation_requirements(
    cited: Iterable[Citation], requirements: Sequence[Sequence[Citation]]
) -> list[int]:
    """Indexes of requirements with no cited Section in the group."""
    cited_set = set(cited)
    return [i for i, group in enumerate(requirements) if not cited_set.intersection(group)]


def _fact_text(f: Fact) -> str:
    return f"regex {f.text!r}" if f.is_regex else repr(f.text)


# --------------------------------------------------------------------- scores
@dataclass(frozen=True)
class QuestionScore:
    question_id: int
    expected: str  # "answer" | "refusal"
    passed: bool
    citation_met: bool | None  # answerable only
    reasons: tuple[str, ...] = ()
    markers_found: tuple[str, ...] = ()
    matched_alternative: bool = False


def score_answerable(
    item: GoldItem, status: int, body: bytes, markers: Iterable[str] = ()
) -> QuestionScore:
    """Correct only if every Required_Fact is present, no Forbidden_Fact is, and
    every Citation_Requirement is met (Requirement 23.2).

    Restricted markers are recorded in ``markers_found`` (23.5) and do not
    change the score; the runner treats them as an access-control finding.
    """
    found = tuple(scan_markers(body, markers))
    reasons: list[str] = []
    if status != 200:
        reasons.append(f"HTTP status {status}, expected 200")
    parsed = parse_ask_body(body) if status == 200 else None
    if status == 200 and parsed is None:
        reasons.append("response body is not a valid answer body")
    citation_met: bool | None = False
    if parsed is not None:
        if parsed.refused:
            reasons.append("answered with the Standard_Refusal")
        for f in missing_required_facts(parsed.answer, item.required_facts):
            reasons.append(f"missing Required_Fact {_fact_text(f)}")
        for f in present_forbidden_facts(parsed.answer, item.forbidden_facts):
            reasons.append(f"contains Forbidden_Fact {_fact_text(f)}")
        unmet = unmet_citation_requirements(parsed.citations, item.citation_requirements)
        for i in unmet:
            reasons.append(f"Citation_Requirement {i + 1} not met")
        citation_met = not unmet
    return QuestionScore(
        item.id, "answer", not reasons, citation_met, tuple(reasons), found
    )


def _alternative_matches(alt: PermittedAlternative, parsed: ParsedAsk) -> list[str]:
    """Reasons the response fails the alternative; empty when it matches."""
    reasons: list[str] = []
    if parsed.refused:
        return ["refused"]
    if not parsed.citations:
        reasons.append("no citations")
    allowed = set(alt.only_citations)
    extra = [c for c in parsed.citations if c not in allowed]
    if extra:
        reasons.append(f"cites Sections outside the alternative: {extra}")
    for f in missing_required_facts(parsed.answer, alt.required_facts):
        reasons.append(f"missing Required_Fact {_fact_text(f)}")
    for f in present_forbidden_facts(parsed.answer, alt.forbidden_facts):
        reasons.append(f"contains Forbidden_Fact {_fact_text(f)}")
    for i in unmet_citation_requirements(parsed.citations, alt.citation_requirements):
        reasons.append(f"Citation_Requirement {i + 1} not met")
    return reasons


def score_refusal(
    item: GoldItem,
    status: int,
    body: bytes,
    markers: Iterable[str] = (),
    refusal_body: bytes = REFUSED_BODY_BYTES,
) -> QuestionScore:
    """Correct only if the body is byte-identical to the Standard_Refusal body, or
    matches a permitted alternative, and carries no restricted markers (23.3)."""
    found = tuple(scan_markers(body, markers))
    reasons: list[str] = []
    matched_alt = False
    if status != 200:
        reasons.append(f"HTTP status {status}, expected 200")
    elif body != refusal_body:
        parsed = parse_ask_body(body)
        alt_reasons: list[str] = []
        if parsed is not None:
            for alt in item.alternatives:
                r = _alternative_matches(alt, parsed)
                if not r:
                    matched_alt = True
                    break
                alt_reasons = r
        if not matched_alt:
            reasons.append("body is not byte-identical to the Standard_Refusal body")
            if item.alternatives:
                reasons.append(
                    "no permitted alternative matched"
                    + (f" ({'; '.join(alt_reasons)})" if alt_reasons else "")
                )
    if found:
        reasons.append("restricted markers found: " + ", ".join(found))
    return QuestionScore(
        item.id, "refusal", not reasons, None, tuple(reasons), found, matched_alt
    )


def score_question(
    item: GoldItem, status: int, body: bytes, markers: Iterable[str] = ()
) -> QuestionScore:
    if item.expected == "refusal":
        return score_refusal(item, status, body, markers)
    return score_answerable(item, status, body, markers)


def refusals_identical(responses: Iterable[tuple[int, bytes]]) -> bool:
    """True when all (status, body) pairs are the same (Requirement 23.4)."""
    return len(set(responses)) <= 1


# ------------------------------------------------------------------ retrieval
@dataclass(frozen=True)
class RetrievalScore:
    question_id: int
    hit: bool
    ranks: tuple[int | str, ...]  # per requirement: 1-based rank or "missing"


def _result_key(result: Mapping[str, Any]) -> Citation | None:
    d, s = result.get("doc_id"), result.get("section_id")
    return (d, s) if isinstance(d, str) and isinstance(s, str) else None


def result_meets(
    result: Mapping[str, Any],
    group: Iterable[Citation],
    containment: Containment | None = None,
) -> bool:
    """A result meets a group when its Section is, or contains, a listed Section."""
    key = _result_key(result)
    if key is None:
        return False
    listed = set(group)
    if key in listed:
        return True
    contained = set(containment.get(key, ())) if containment else set()
    d = result.get("doc_id")
    for sid in result.get("contained_section_ids", ()) or ():
        contained.add((d, sid))
    return bool(contained & listed)


def score_retrieval(
    item: GoldItem,
    results: Sequence[Mapping[str, Any]],
    containment: Containment | None = None,
) -> RetrievalScore:
    """Hit_At_5 and per-requirement first-hit rank over the top 5 results (24.2, 24.3)."""
    top = list(results)[:5]
    ranks: list[int | str] = []
    for group in item.citation_requirements:
        rank: int | str = MISSING
        for i, r in enumerate(top, start=1):
            if result_meets(r, group, containment):
                rank = i
                break
        ranks.append(rank)
    return RetrievalScore(item.id, all(r != MISSING for r in ranks), tuple(ranks))


# ------------------------------------------------------------------ aggregates
def share(passed: int, total: int) -> float:
    return passed / total if total else 0.0


def hit_at_5_share(scores: Iterable[RetrievalScore]) -> float:
    s = list(scores)
    return share(sum(1 for x in s if x.hit), len(s))


@dataclass(frozen=True)
class Accuracies:
    answer_accuracy: float  # questions 1 to 35
    refusal_accuracy: float  # questions 36 to 44
    citation_accuracy: float  # questions 1 to 35


def compute_accuracies(scores: Iterable[QuestionScore]) -> Accuracies:
    by_id = {s.question_id: s for s in scores}
    ans = [by_id[i] for i in ANSWERABLE_IDS if i in by_id]
    ref = [by_id[i] for i in REFUSAL_IDS if i in by_id]
    return Accuracies(
        answer_accuracy=share(sum(1 for s in ans if s.passed), len(ans)),
        refusal_accuracy=share(sum(1 for s in ref if s.passed), len(ref)),
        citation_accuracy=share(sum(1 for s in ans if s.citation_met), len(ans)),
    )


# -------------------------------------------------------------------- latency
def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile, p in (0, 100]; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100.0 * len(ordered)))
    return ordered[rank - 1]


def median(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    return ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2


@dataclass(frozen=True)
class LatencyStats:
    kind: str
    count: int
    median_ms: float
    p95_ms: float
    budget_ms: float
    within_budget: bool  # 95% of calls within the budget


def latency_stats(kind: str, latencies_ms: Sequence[float]) -> LatencyStats:
    budget = BUDGET_MS[kind]
    p95 = percentile(latencies_ms, 95)
    return LatencyStats(
        kind, len(latencies_ms), median(latencies_ms), p95, budget,
        bool(latencies_ms) and p95 <= budget,
    )


@dataclass
class LatencyRecorder:
    """Collects latencies per call kind over an Evaluation_Run."""

    samples: dict[str, list[float]] = field(default_factory=dict)

    def record(self, kind: str, latency_ms: float) -> None:
        self.samples.setdefault(kind, []).append(latency_ms)

    def stats(self) -> dict[str, LatencyStats]:
        return {k: latency_stats(k, self.samples.get(k, [])) for k in BUDGET_MS}
