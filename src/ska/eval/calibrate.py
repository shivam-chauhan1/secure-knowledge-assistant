"""Relevance_Threshold calibration (task 15.7; Requirements 6.4, 27.5).

Runs the Retriever in-process against the built Index with the threshold
disabled and records:

* for each answerable question (1 to 35), the Rerank_Score of the first result in
  the top 5 that meets each citation requirement (the expected Section), and
* for each refusal question (36 to 44), the top Rerank_Score returned.

The recommended default is below the lowest expected-Section score. Output:
``reports/calibration/threshold.json``. Run with::

    docker compose run --rm eval python -m ska.eval.calibrate [--apply]

``--apply`` also rewrites the default in ``src/ska/config.py`` and ``.env.example``.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ska.eval.gold import GoldItem, GoldSet, load_gold_set_or_exit
from ska.eval.scoring import Containment, result_meets

TEAM_FOR_KEY = {"general_key": "general", "finance_key": "finance", "hr_key": "hr"}
DEFAULT_OUTPUT = Path("reports") / "calibration" / "threshold.json"
DEFAULT_MARGIN = 0.5
TOP_N = 5  # Hit_At_5 (Requirement 24.2)

# search(query, team) -> results in descending Rerank_Score order, as dicts with
# doc_id, section_id and rerank_score, retrieved with the threshold disabled.
SearchFn = Callable[[str, str], Sequence[Mapping[str, Any]]]


def recommend_threshold(lowest_expected: float | None, margin: float = DEFAULT_MARGIN) -> float | None:
    """A value strictly below ``lowest_expected`` (rounded down to one decimal)."""
    if lowest_expected is None:
        return None
    value = math.floor((lowest_expected - margin) * 10) / 10
    if value >= lowest_expected:  # guard against float rounding
        value = lowest_expected - margin
    return value


def calibrate(
    gold: GoldSet,
    search: SearchFn,
    containment: Containment | None = None,
    margin: float = DEFAULT_MARGIN,
) -> dict[str, Any]:
    """Collect the scores and the recommended threshold. Pure given ``search``."""
    answerable: list[dict[str, Any]] = []
    refusals: list[dict[str, Any]] = []
    expected_scores: list[float] = []
    missing = 0

    for item in gold.items:
        team = TEAM_FOR_KEY[item.test_key]
        results = list(search(item.question, team))
        if item.expected == "answer":
            top = results[:TOP_N]
            per_req: list[float | None] = []
            for group in item.citation_requirements:
                score: float | None = None
                for r in top:
                    if result_meets(r, group, containment):
                        score = float(r["rerank_score"])
                        break
                per_req.append(score)
                if score is None:
                    missing += 1
                else:
                    expected_scores.append(score)
            answerable.append({"question_id": item.id, "expected_section_scores": per_req})
        else:
            top_score = float(results[0]["rerank_score"]) if results else None
            refusals.append({"question_id": item.id, "top_score": top_score})

    lowest = min(expected_scores) if expected_scores else None
    refusal_scores = [r["top_score"] for r in refusals if r["top_score"] is not None]
    return {
        "answerable": answerable,
        "refusals": refusals,
        "lowest_expected_score": lowest,
        "highest_refusal_top_score": max(refusal_scores) if refusal_scores else None,
        "expected_sections_not_in_top_5": missing,
        "margin": margin,
        "recommended_threshold": recommend_threshold(lowest, margin),
    }


def containment_from_sections(records: Sequence[Any]) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """Chapter -> its Subsections, from SectionRecords (parent_chapter_id)."""
    out: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for r in records:
        if r.parent_chapter_id:
            out.setdefault((r.doc_id, r.parent_chapter_id), []).append((r.doc_id, r.section_id))
    return out


def write_report(report: Mapping[str, Any], path: str | Path = DEFAULT_OUTPUT) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return p


def apply_default(
    value: float,
    config_path: str | Path = Path("src") / "ska" / "config.py",
    env_example_path: str | Path = ".env.example",
) -> None:
    """Rewrite the default Relevance_Threshold in config.py and .env.example."""
    cfg = Path(config_path)
    text = cfg.read_text(encoding="utf-8")
    new, n = re.subn(
        r"^DEFAULT_RELEVANCE_THRESHOLD = .*$",
        f"DEFAULT_RELEVANCE_THRESHOLD = {value!r}",
        text,
        flags=re.MULTILINE,
    )
    if n != 1:
        raise RuntimeError("DEFAULT_RELEVANCE_THRESHOLD not found in config.py")
    new = re.sub(
        r"^# Permissive on purpose.*$",
        "# Calibrated by `python -m ska.eval.calibrate` (task 15.7): below the lowest "
        "expected-Section score.",
        new,
        flags=re.MULTILINE,
    )
    cfg.write_text(new, encoding="utf-8", newline="\n")
    env = Path(env_example_path)
    etext = env.read_text(encoding="utf-8")
    enew, m = re.subn(
        r"^RELEVANCE_THRESHOLD=.*$", f"RELEVANCE_THRESHOLD={value!r}", etext, flags=re.MULTILINE
    )
    if m != 1:
        raise RuntimeError("RELEVANCE_THRESHOLD not found in .env.example")
    env.write_text(enew, encoding="utf-8", newline="\n")


def _build_search() -> tuple[SearchFn, Containment]:
    """Real Retriever over the built Index with the threshold disabled."""
    from ska.config import load_config
    from ska.retrieve.index import load_index
    from ska.retrieve.models import Embedder, Reranker
    from ska.retrieve.retriever import Retriever

    cfg = load_config()
    index = load_index(cfg.index_dir, cfg.access_policy)
    embedder = Embedder(cfg.embedding_model, cfg.embedding_revision, cfg.threads)
    reranker = Reranker(
        cfg.reranker_model, cfg.reranker_revision, cfg.reranker_max_length, cfg.threads
    )
    retriever = Retriever(
        index,
        embedder,
        reranker,
        candidate_pool_size=cfg.candidate_pool_size,
        relevance_threshold=float("-inf"),
    )

    def search(query: str, team: str) -> list[dict[str, Any]]:
        return [
            {
                "doc_id": r.meta.doc_id,
                "section_id": r.meta.section_id,
                "rerank_score": r.rerank_score,
            }
            for r in retriever.search(query, team, TOP_N)
        ]

    records = [s for secs in index.team_sections.values() for s in secs]
    return search, containment_from_sections(records)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ska.eval.calibrate")
    parser.add_argument("--gold", default=None, help="Gold_Set path (default eval/gold_set.json)")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    parser.add_argument("--apply", action="store_true", help="write the default to config.py and .env.example")
    args = parser.parse_args(argv)

    gold = load_gold_set_or_exit(args.gold) if args.gold else load_gold_set_or_exit()
    try:
        search, containment = _build_search()
    except Exception as exc:  # missing Index or offline models
        print(f"cannot run calibration: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    report = calibrate(gold, search, containment, args.margin)
    path = write_report(report, args.output)
    rec = report["recommended_threshold"]
    print(f"wrote {path}; lowest expected score={report['lowest_expected_score']}; recommended={rec}")
    if args.apply:
        if rec is None:
            print("no expected-Section scores; default left unchanged", file=sys.stderr)
            return 1
        apply_default(rec)
        print(f"default Relevance_Threshold set to {rec}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
