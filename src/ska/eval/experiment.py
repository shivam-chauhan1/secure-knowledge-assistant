"""Chunking experiment (Requirement 26).

Runs questions 15 to 35 against the default services (Subsection_Strategy) and
the ``experiment`` profile services (Chapter_Strategy), after checking from both
Index manifests that only the Chunking_Strategy differs. Reports, per strategy,
the Hit_At_5 share and the subsection Citation_Accuracy of the POST /ask answers
(an answer counts only when it cites the expected Subsection exactly, so a
Chapter citation does not count), plus the per-question results of questions 31
and 35. Saves ``reports/chunking_experiment.json``.

Command line (inside the eval container or on the host)::

    python -m ska.eval.experiment

Environment: ``EVAL_API_URL``, ``EVAL_MCP_URL``, ``EVAL_API_CHAPTER_URL``,
``EVAL_MCP_CHAPTER_URL``, ``EVAL_GENERAL_KEY``, ``EVAL_FINANCE_KEY``,
``EVAL_HR_KEY``, ``EVAL_INDEX_DIR`` and ``EVAL_INDEX_CHAPTER_DIR`` (Index
directories holding ``manifest.json``).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ska.config import CHAPTER_STRATEGY, SUBSECTION_STRATEGY
from ska.eval.clients import AskClient, AskResponse, McpClient, McpResponse
from ska.eval.gold import Citation, GoldItem, GoldSet, load_gold_set
from ska.eval.scoring import (
    Containment,
    QuestionScore,
    RetrievalScore,
    hit_at_5_share,
    score_answerable,
    score_retrieval,
    share,
)
from ska.retrieve.index import MANIFEST_FILE, SECTIONS_FILE

EXPERIMENT_IDS = tuple(range(15, 36))  # questions 15 to 35
DETAIL_IDS = (31, 35)
DEFAULT_OUTPUT = Path("reports") / "chunking_experiment.json"

# Manifest entries that legitimately differ between strategies: the strategy
# itself, the fingerprint (it hashes the strategy) and the Chunk count.
_ALLOWED_TOP = frozenset({"chunking_strategy", "fingerprint"})
_ALLOWED_COUNTS = frozenset({"chunks"})

SearchFn = Callable[[str, str], McpResponse]  # (query, api_key) -> response
AskFn = Callable[[str, str], AskResponse]  # (question, api_key) -> response


class ExperimentError(Exception):
    """The experiment cannot run or its precondition failed."""


# ------------------------------------------------------------------ manifests
def manifest_differences(a: Mapping[str, Any], b: Mapping[str, Any]) -> list[str]:
    """Names of manifest entries that differ, ignoring the allowed ones."""
    diffs: list[str] = []
    for key in sorted(set(a) | set(b)):
        if key in _ALLOWED_TOP:
            continue
        if key == "counts":
            ca, cb = dict(a.get(key) or {}), dict(b.get(key) or {})
            for ck in sorted(set(ca) | set(cb)):
                if ck not in _ALLOWED_COUNTS and ca.get(ck) != cb.get(ck):
                    diffs.append(f"counts.{ck}")
        elif a.get(key) != b.get(key):
            diffs.append(key)
    return diffs


def check_manifests(
    subsection: Mapping[str, Any], chapter: Mapping[str, Any]
) -> dict[str, Any]:
    """Verify only the Chunking_Strategy differs; raise ExperimentError otherwise."""
    if subsection.get("chunking_strategy") != SUBSECTION_STRATEGY:
        raise ExperimentError(
            f"default Index uses chunking_strategy={subsection.get('chunking_strategy')!r}, "
            f"expected {SUBSECTION_STRATEGY!r}"
        )
    if chapter.get("chunking_strategy") != CHAPTER_STRATEGY:
        raise ExperimentError(
            f"experiment Index uses chunking_strategy={chapter.get('chunking_strategy')!r}, "
            f"expected {CHAPTER_STRATEGY!r}"
        )
    diffs = manifest_differences(subsection, chapter)
    if diffs:
        raise ExperimentError(
            "Index manifests differ in more than the Chunking_Strategy: " + ", ".join(diffs)
        )
    return {
        "only_chunking_strategy_differs": True,
        "subsection": dict(subsection),
        "chapter": dict(chapter),
    }


def read_manifest_file(index_dir: str | Path) -> dict[str, Any]:
    path = Path(index_dir) / MANIFEST_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExperimentError(f"cannot read Index manifest {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ExperimentError(f"Index manifest {path} is not a JSON object")
    return data


def read_containment(index_dir: str | Path) -> dict[Citation, list[Citation]]:
    """Chapter -> its Subsections, from ``sections.jsonl``; empty if unreadable."""
    out: dict[Citation, list[Citation]] = {}
    path = Path(index_dir) / SECTIONS_FILE
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                row = json.loads(line)
                parent = row.get("parent_chapter_id")
                if parent:
                    out.setdefault((row["doc_id"], parent), []).append(
                        (row["doc_id"], row["section_id"])
                    )
    except (OSError, ValueError, KeyError):
        return {}
    return out


# ------------------------------------------------------------------ one stack
@dataclass(frozen=True)
class QuestionResult:
    question_id: int
    hit: bool
    ranks: tuple[int | str, ...]
    answer_passed: bool
    citation_correct: bool
    cited: tuple[Citation, ...]
    reasons: tuple[str, ...]


def parse_search_results(payload: bytes) -> list[dict[str, Any]]:
    """Result list of a search_knowledge payload; empty when not found or malformed."""
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return []
    results = data.get("results") if isinstance(data, dict) else None
    return [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []


def _cited(body: bytes) -> tuple[Citation, ...]:
    from ska.eval.scoring import parse_ask_body

    parsed = parse_ask_body(body)
    return parsed.citations if parsed else ()


def run_strategy(
    items: Sequence[GoldItem],
    search: SearchFn,
    ask: AskFn,
    keys: Mapping[str, str],
    containment: Containment | None = None,
    markers: Mapping[str, Sequence[str]] | None = None,
) -> list[QuestionResult]:
    """Retrieve (top 5) and ask every item against one stack."""
    out: list[QuestionResult] = []
    for item in items:
        key = keys[item.test_key]
        found = search(item.question, key)
        rscore: RetrievalScore = score_retrieval(
            item, parse_search_results(found.payload), containment
        )
        answer = ask(item.question, key)
        qscore: QuestionScore = score_answerable(
            item, answer.status, answer.body, (markers or {}).get(item.test_key, ())
        )
        out.append(
            QuestionResult(
                question_id=item.id,
                hit=rscore.hit,
                ranks=rscore.ranks,
                answer_passed=qscore.passed,
                citation_correct=bool(qscore.citation_met),
                cited=_cited(answer.body),
                reasons=qscore.reasons,
            )
        )
    return out


def summarize(results: Sequence[QuestionResult]) -> dict[str, Any]:
    n = len(results)
    return {
        "questions": n,
        "hit_at_5_share": share(sum(1 for r in results if r.hit), n),
        "citation_accuracy": share(sum(1 for r in results if r.citation_correct), n),
    }


def _result_json(r: QuestionResult) -> dict[str, Any]:
    d = asdict(r)
    d["cited"] = [list(c) for c in r.cited]
    d["ranks"] = list(r.ranks)
    d["reasons"] = list(r.reasons)
    return d


# ----------------------------------------------------------------- experiment
def select_items(gold: GoldSet) -> list[GoldItem]:
    by_id = {i.id: i for i in gold.items}
    missing = [q for q in EXPERIMENT_IDS if q not in by_id]
    if missing:
        raise ExperimentError(f"Gold_Set lacks questions {missing}")
    return [by_id[q] for q in EXPERIMENT_IDS]


def run_experiment(
    gold: GoldSet,
    *,
    subsection_manifest: Mapping[str, Any],
    chapter_manifest: Mapping[str, Any],
    subsection_stack: tuple[SearchFn, AskFn],
    chapter_stack: tuple[SearchFn, AskFn],
    keys: Mapping[str, str],
    subsection_containment: Containment | None = None,
    chapter_containment: Containment | None = None,
    markers: Mapping[str, Sequence[str]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run the experiment and return the report dict (not yet saved)."""
    comparison = check_manifests(subsection_manifest, chapter_manifest)  # before any call
    items = select_items(gold)
    per_strategy: dict[str, list[QuestionResult]] = {
        SUBSECTION_STRATEGY: run_strategy(
            items, *subsection_stack, keys, subsection_containment, markers
        ),
        CHAPTER_STRATEGY: run_strategy(
            items, *chapter_stack, keys, chapter_containment, markers
        ),
    }
    return {
        "generated_at": (now or datetime.now(timezone.utc)).isoformat(),
        "questions": list(EXPERIMENT_IDS),
        "manifest_check": comparison,
        "strategies": {
            name: {
                **summarize(res),
                "chunking_strategy": name,
            }
            for name, res in per_strategy.items()
        },
        "per_question": {
            str(q): {
                name: _result_json(next(r for r in res if r.question_id == q))
                for name, res in per_strategy.items()
            }
            for q in DETAIL_IDS
        },
        "all_questions": {
            name: [_result_json(r) for r in res] for name, res in per_strategy.items()
        },
    }


def save_report(report: Mapping[str, Any], path: str | Path = DEFAULT_OUTPUT) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return p


# ------------------------------------------------------------------------ CLI
def _env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise ExperimentError(f"environment variable {name} is not set")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ska.eval.experiment", description=__doc__)
    parser.add_argument("--gold", default=None, help="path to the Gold_Set file")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        gold = load_gold_set(args.gold) if args.gold else load_gold_set()
        keys = {
            "general_key": _env("EVAL_GENERAL_KEY"),
            "finance_key": _env("EVAL_FINANCE_KEY"),
            "hr_key": _env("EVAL_HR_KEY"),
        }
        index_dir = _env("EVAL_INDEX_DIR", "/data/index")
        chapter_dir = _env("EVAL_INDEX_CHAPTER_DIR", "/data/index-chapter")
        with (
            AskClient(_env("EVAL_API_URL", "http://api:8000")) as ask_s,
            AskClient(_env("EVAL_API_CHAPTER_URL", "http://api-chapter:8000")) as ask_c,
            McpClient(_env("EVAL_MCP_URL", "http://mcp:8001")) as mcp_s,
            McpClient(_env("EVAL_MCP_CHAPTER_URL", "http://mcp-chapter:8001")) as mcp_c,
        ):
            from ska.eval.runner import TrackedAsk
            from ska.eval.scoring import LatencyRecorder

            delay = float(os.environ.get("EVAL_ASK_DELAY_S") or 0)
            retries = int(os.environ.get("EVAL_ASK_RETRIES") or 0)
            scratch = LatencyRecorder()
            paced_s = TrackedAsk(ask_s, scratch, delay_s=delay, retries=retries)
            paced_c = TrackedAsk(ask_c, scratch, delay_s=delay, retries=retries)
            report = run_experiment(
                gold,
                subsection_manifest=read_manifest_file(index_dir),
                chapter_manifest=read_manifest_file(chapter_dir),
                subsection_stack=(
                    lambda q, k: mcp_s.search_knowledge(q, 5, k),
                    lambda q, k: paced_s.ask(q, k),
                ),
                chapter_stack=(
                    lambda q, k: mcp_c.search_knowledge(q, 5, k),
                    lambda q, k: paced_c.ask(q, k),
                ),
                keys=keys,
                subsection_containment=read_containment(index_dir),
                chapter_containment=read_containment(chapter_dir),
                markers=gold.restricted_content_markers,
            )
    except ExperimentError as exc:
        print(f"chunking experiment failed: {exc}", file=sys.stderr)
        return 1
    path = save_report(report, args.output)
    for name, s in report["strategies"].items():
        print(
            f"{name}: Hit_At_5 {s['hit_at_5_share']:.3f}, "
            f"Citation_Accuracy {s['citation_accuracy']:.3f}"
        )
    print(f"saved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
