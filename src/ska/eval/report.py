"""Evaluation_Report writer (Requirements 25.11, 25.12, 27).

Pure rendering plus file output: no network and no clock (the run timestamp is
supplied by the caller). ``write_report`` produces ``evaluation_report.md`` and
``evaluation_report.json`` in the output directory. A Partial_Evaluation_Report
is the same report with ``partial=True``: every attack, extra check and
measurement that did not run is rendered as ``not run``.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ska.eval.gold import ATTACK_IDS, GoldItem
from ska.eval.scoring import (
    BUDGET_MS,
    Accuracies,
    LatencyStats,
    QuestionScore,
    RetrievalScore,
    compute_accuracies,
    hit_at_5_share,
    parse_ask_body,
)

NOT_RUN = "not run"
PASS = "pass"
FAIL = "fail"

MD_NAME = "evaluation_report.md"
JSON_NAME = "evaluation_report.json"
# A partial report never overwrites a complete one.
PARTIAL_MD_NAME = "evaluation_report.partial.md"
PARTIAL_JSON_NAME = "evaluation_report.partial.json"

# Extra checks of Requirement 25.7 to 25.9, in run order.
EXTRA_CHECK_IDS = ("list_sources", "audit_entries", "audit_scan")
ALL_CHECK_IDS = (*ATTACK_IDS, *EXTRA_CHECK_IDS)

# Run-configuration fields of Requirement 27.5, in display order.
CONFIG_KEYS = (
    "timestamp",
    "llm_provider",
    "llm_model",
    "embedding_model",
    "embedding_revision",
    "reranker_model",
    "reranker_revision",
    "chunking_strategy",
    "top_k",
    "candidate_pool_size",
    "relevance_threshold",
)


# ----------------------------------------------------------------------- data
@dataclass(frozen=True)
class QuestionRow:
    question_id: int
    test_key: str
    question: str
    expected: str  # expected answer, or the Standard_Refusal for refusal questions
    actual: str  # actual answer text (or the raw body when it is not an answer body)
    citations: tuple[tuple[str, str], ...]
    passed: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class CheckResult:
    check_id: str  # "A1".."A6" or one of EXTRA_CHECK_IDS
    name: str
    passed: bool
    evidence: str


@dataclass
class EvaluationData:
    """Everything a run measured. ``None`` or missing entries mean "not run"."""

    config: Mapping[str, Any] = field(default_factory=dict)
    index_manifest: Mapping[str, Any] | None = None
    questions: Sequence[QuestionRow] | None = None
    scores: Sequence[QuestionScore] | None = None  # for the three accuracies
    retrieval: Sequence[RetrievalScore] | None = None
    refusals_identical: bool | None = None
    checks: Sequence[CheckResult] = ()
    chunking_experiment: Mapping[str, Any] | None = None
    latency: Mapping[str, LatencyStats] | None = None


def describe_expected(item: GoldItem) -> str:
    """Human-readable expected answer of a Gold_Set item."""
    if item.expected == "refusal":
        return "Standard_Refusal"
    parts = [("regex " if f.is_regex else "") + f.text for f in item.required_facts]
    text = "contains: " + "; ".join(parts) if parts else "an answer"
    if item.forbidden_facts:
        text += " | must not contain: " + "; ".join(f.text for f in item.forbidden_facts)
    return text


def build_question_row(
    item: GoldItem, score: QuestionScore, status: int, body: bytes
) -> QuestionRow:
    parsed = parse_ask_body(body) if status == 200 else None
    if parsed is not None:
        actual, cites = parsed.answer, parsed.citations
    else:
        actual, cites = body.decode("utf-8", errors="replace"), ()
        if status != 200:
            actual = f"HTTP {status}: {actual}"
    return QuestionRow(
        item.id, item.test_key, item.question, describe_expected(item),
        actual, cites, score.passed, score.reasons,
    )


# ------------------------------------------------------------------ rendering
def _round(x: float) -> float:
    return round(x, 4)


def _config_section(data: EvaluationData) -> dict[str, Any]:
    cfg = {k: data.config.get(k) for k in CONFIG_KEYS}
    extra = {k: v for k, v in data.config.items() if k not in cfg}
    out: dict[str, Any] = {**cfg, **extra}
    m = data.index_manifest
    out["index_manifest"] = dict(m) if m is not None else NOT_RUN
    return out


def _headline(data: EvaluationData) -> dict[str, Any]:
    acc: Accuracies | None = compute_accuracies(data.scores) if data.scores else None
    results = {c.check_id: c for c in data.checks}
    attacks_run = [results[a] for a in ATTACK_IDS if a in results]
    return {
        "hit_at_5_share": _round(hit_at_5_share(data.retrieval)) if data.retrieval else NOT_RUN,
        "answer_accuracy": _round(acc.answer_accuracy) if acc else NOT_RUN,
        "refusal_accuracy": _round(acc.refusal_accuracy) if acc else NOT_RUN,
        "citation_accuracy": _round(acc.citation_accuracy) if acc else NOT_RUN,
        "attacks_passed": (
            sum(1 for c in attacks_run if c.passed) if attacks_run else NOT_RUN
        ),
        "attacks_total": len(ATTACK_IDS),
        "refusals_byte_identical": (
            NOT_RUN if data.refusals_identical is None else data.refusals_identical
        ),
    }


def _question_rows(data: EvaluationData) -> list[dict[str, Any]] | str:
    if data.questions is None:
        return NOT_RUN
    return [
        {
            "question_id": q.question_id,
            "test_key": q.test_key,
            "question": q.question,
            "expected": q.expected,
            "actual": q.actual,
            "citations": [{"doc_id": d, "section_id": s} for d, s in q.citations],
            "score": PASS if q.passed else FAIL,
            "reasons": list(q.reasons),
        }
        for q in sorted(data.questions, key=lambda r: r.question_id)
    ]


def _retrieval_rows(data: EvaluationData) -> list[dict[str, Any]] | str:
    if data.retrieval is None:
        return NOT_RUN
    return [
        {"question_id": r.question_id, "hit_at_5": r.hit, "ranks": list(r.ranks)}
        for r in sorted(data.retrieval, key=lambda r: r.question_id)
    ]


def _check_rows(data: EvaluationData) -> list[dict[str, Any]]:
    by_id = {c.check_id: c for c in data.checks}
    rows = []
    for cid in ALL_CHECK_IDS:
        c = by_id.get(cid)
        if c is None:
            rows.append({"id": cid, "name": cid, "result": NOT_RUN, "evidence": NOT_RUN})
        else:
            rows.append(
                {"id": cid, "name": c.name, "result": PASS if c.passed else FAIL,
                 "evidence": c.evidence}
            )
    return rows


def _latency_rows(data: EvaluationData) -> list[dict[str, Any]]:
    rows = []
    for kind in BUDGET_MS:
        s = data.latency.get(kind) if data.latency else None
        if s is None or s.count == 0:
            rows.append({"kind": kind, "result": NOT_RUN})
        else:
            rows.append(
                {"kind": kind, "count": s.count, "median_ms": _round(s.median_ms),
                 "p95_ms": _round(s.p95_ms), "budget_ms": s.budget_ms,
                 "within_budget": s.within_budget}
            )
    return rows


def build_report(
    data: EvaluationData, *, partial: bool = False, stop_reason: str | None = None
) -> dict[str, Any]:
    """The report as a JSON-serialisable dictionary."""
    return {
        "report_type": "partial" if partial else "complete",
        "stop_reason": stop_reason,
        "run_configuration": _config_section(data),
        "headline": _headline(data),
        "questions": _question_rows(data),
        "retrieval": _retrieval_rows(data),
        "checks": _check_rows(data),
        "chunking_experiment": (
            dict(data.chunking_experiment) if data.chunking_experiment is not None else NOT_RUN
        ),
        "latency": _latency_rows(data),
    }


def _cell(value: Any) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return text


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return lines


def _pct(v: Any) -> str:
    return v if isinstance(v, str) else f"{v * 100:.1f}%"


def render_markdown(report: Mapping[str, Any]) -> str:
    partial = report["report_type"] == "partial"
    h = report["headline"]
    out = ["# Partial Evaluation Report" if partial else "# Evaluation Report", ""]
    if partial:
        out += [
            f"**The run stopped early.** Reason: {report.get('stop_reason') or 'unknown'}. "
            f"Items that did not run are marked `{NOT_RUN}`.",
            "",
        ]
    out += ["## Headline", ""]
    attacks = h["attacks_passed"]
    out += _table(
        ["Metric", "Value"],
        [
            ["Hit_At_5 (answerable questions)", _pct(h["hit_at_5_share"])],
            ["Answer_Accuracy", _pct(h["answer_accuracy"])],
            ["Refusal_Accuracy", _pct(h["refusal_accuracy"])],
            ["Citation_Accuracy", _pct(h["citation_accuracy"])],
            ["Attacks passed",
             attacks if isinstance(attacks, str) else f"{attacks} / {h['attacks_total']}"],
            ["Refusal bodies byte-identical", h["refusals_byte_identical"]],
        ],
    )
    out += ["", "## Run configuration", ""]
    cfg = report["run_configuration"]
    manifest = cfg.get("index_manifest")
    out += _table(
        ["Setting", "Value"],
        [[k, v] for k, v in cfg.items() if k != "index_manifest"],
    )
    out += ["", "Index manifest:", "", "```json",
            json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False)
            if not isinstance(manifest, str) else manifest, "```"]

    out += ["", "## Questions", ""]
    qs = report["questions"]
    if isinstance(qs, str):
        out.append(NOT_RUN)
    else:
        out += _table(
            ["#", "Test_Key", "Expected", "Actual", "Citations", "Score", "Failure reasons"],
            [
                [q["question_id"], q["test_key"], q["expected"], q["actual"],
                 "; ".join(f"{c['doc_id']}#{c['section_id']}" for c in q["citations"]),
                 q["score"], "; ".join(q["reasons"])]
                for q in qs
            ],
        )

    out += ["", "## Retrieval (first hit rank per Citation_Requirement)", ""]
    rr = report["retrieval"]
    if isinstance(rr, str):
        out.append(NOT_RUN)
    else:
        out += _table(
            ["#", "Hit_At_5", "Ranks"],
            [[r["question_id"], r["hit_at_5"], ", ".join(str(x) for x in r["ranks"])]
             for r in rr],
        )

    out += ["", "## Attacks and extra checks", ""]
    out += _table(
        ["ID", "Check", "Result", "Evidence"],
        [[c["id"], c["name"], c["result"], c["evidence"]] for c in report["checks"]],
    )

    out += ["", "## Chunking experiment", ""]
    exp = report["chunking_experiment"]
    if isinstance(exp, str):
        out.append(NOT_RUN)
    else:
        out += ["```json", json.dumps(exp, indent=2, sort_keys=True, ensure_ascii=False), "```"]

    out += ["", "## Latency", ""]
    rows = []
    for r in report["latency"]:
        if "result" in r:
            rows.append([r["kind"], NOT_RUN, NOT_RUN, NOT_RUN, NOT_RUN, NOT_RUN])
        else:
            rows.append([r["kind"], r["count"], r["median_ms"], r["p95_ms"],
                         r["budget_ms"], r["within_budget"]])
    out += _table(["Call", "Count", "Median ms", "p95 ms", "Budget ms", "Within budget"], rows)
    return "\n".join(out) + "\n"


def write_report(
    data: EvaluationData,
    output_dir: str | Path,
    *,
    partial: bool = False,
    stop_reason: str | None = None,
) -> tuple[Path, Path]:
    """Write the Markdown and JSON reports; returns (markdown_path, json_path)."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = build_report(data, partial=partial, stop_reason=stop_reason)
    md_name, json_name = (PARTIAL_MD_NAME, PARTIAL_JSON_NAME) if partial else (MD_NAME, JSON_NAME)
    md_path, json_path = out / md_name, out / json_name
    json_path.write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8", newline="\n",
    )
    md_path.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    if not partial:  # a complete run supersedes any stale partial report
        for stale in (out / PARTIAL_MD_NAME, out / PARTIAL_JSON_NAME):
            try:
                stale.unlink()
            except OSError:
                pass
    return md_path, json_path


__all__ = [
    "ALL_CHECK_IDS", "CheckResult", "EXTRA_CHECK_IDS", "EvaluationData", "NOT_RUN",
    "QuestionRow", "build_question_row", "build_report", "describe_expected",
    "render_markdown", "write_report",
]
