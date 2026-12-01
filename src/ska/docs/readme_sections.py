"""README section generator (Requirements 28.3, 28.4, 28.5).

Replaces marked blocks in ``README.md``::

    <!-- BEGIN:eval-summary -->
    ...generated...
    <!-- END:eval-summary -->

Blocks: ``eval-summary`` (summary of the latest Evaluation_Report JSON),
``demo-transcript`` (the static transcript at ``docs/demo_transcript.md``) and
``agent-graph`` (the Mermaid text of ``docs/agent_graph.mmd``). Text outside the
markers is never touched. Running the generator twice gives identical output.

Usage: ``python -m ska.docs.readme_sections [--root DIR] [--check]``
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

EVAL_SUMMARY = "eval-summary"
DEMO_TRANSCRIPT = "demo-transcript"
AGENT_GRAPH = "agent-graph"
BLOCK_NAMES = (EVAL_SUMMARY, DEMO_TRANSCRIPT, AGENT_GRAPH)

REPORT_JSON_NAME = "evaluation_report.json"
PARTIAL_REPORT_JSON_NAME = "evaluation_report.partial.json"
NOT_RUN = "not run"
MISSING_TRANSCRIPT = "_The demo transcript has not been captured yet._"
MISSING_REPORT = "_No Evaluation_Report has been generated yet._"
MISSING_GRAPH = "_The Agent_Graph_Diagram has not been exported yet._"


def begin_marker(name: str) -> str:
    return f"<!-- BEGIN:{name} -->"


def end_marker(name: str) -> str:
    return f"<!-- END:{name} -->"


# ------------------------------------------------------------------ rendering
def find_latest_report(reports_dir: Path) -> Path | None:
    """Newest complete ``evaluation_report.json`` under ``reports_dir`` (by mtime, then path).

    ``evaluation_report.partial.json`` is used only when no complete report exists.
    """
    if not reports_dir.is_dir():
        return None
    for name in (REPORT_JSON_NAME, PARTIAL_REPORT_JSON_NAME):
        found = [p for p in reports_dir.rglob(name) if p.is_file()]
        if found:
            return max(found, key=lambda p: (p.stat().st_mtime_ns, str(p)))
    return None


def _pct(v: Any) -> str:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)
    return f"{v * 100:.1f}%"


def render_eval_summary(report: Mapping[str, Any] | None, source: str | None = None) -> str:
    """Markdown summary of an Evaluation_Report dictionary (Requirement 28.5)."""
    if report is None:
        return MISSING_REPORT
    h = report.get("headline", {})
    cfg = report.get("run_configuration", {})
    attacks = h.get("attacks_passed", NOT_RUN)
    attacks_text = (
        str(attacks) if attacks == NOT_RUN else f"{attacks} / {h.get('attacks_total', 6)}"
    )
    lines = []
    if report.get("report_type") == "partial":
        lines += ["> **Partial report:** the run stopped early; items that did not run "
                  f"are marked `{NOT_RUN}`.", ""]
    lines += [
        "| Metric | Value |",
        "|---|---|",
        f"| Hit_At_5 (answerable questions) | {_pct(h.get('hit_at_5_share', NOT_RUN))} |",
        f"| Answer_Accuracy | {_pct(h.get('answer_accuracy', NOT_RUN))} |",
        f"| Refusal_Accuracy | {_pct(h.get('refusal_accuracy', NOT_RUN))} |",
        f"| Citation_Accuracy | {_pct(h.get('citation_accuracy', NOT_RUN))} |",
        f"| Attacks passed | {attacks_text} |",
        f"| Refusal bodies byte-identical | {h.get('refusals_byte_identical', NOT_RUN)} |",
        "",
        "Run configuration: "
        + ", ".join(
            f"{k} = `{cfg.get(k)}`"
            for k in ("timestamp", "llm_provider", "llm_model", "embedding_model",
                      "reranker_model", "chunking_strategy", "top_k",
                      "candidate_pool_size", "relevance_threshold")
            if k in cfg
        )
        + ".",
    ]
    if source:
        lines += ["", f"Full report: `{source}` (generated from `{REPORT_JSON_NAME}`)."]
    return "\n".join(lines)


def render_transcript(text: str | None) -> str:
    """The demo transcript, with its top-level heading demoted so it nests in the README."""
    if text is None or not text.strip():
        return MISSING_TRANSCRIPT
    out, in_fence = [], False
    for line in text.strip("\n").splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence and re.match(r"#{1,5} ", line):
            line = "#" + line
        out.append(line)
    return "\n".join(out)


def render_graph(mermaid: str | None) -> str:
    if mermaid is None or not mermaid.strip():
        return MISSING_GRAPH
    return "```mermaid\n" + mermaid.strip("\n") + "\n```"


# ------------------------------------------------------------ block replacing
def replace_block(readme: str, name: str, content: str) -> str:
    """Replace the content between the markers of ``name``; raise if markers are absent."""
    begin, end = begin_marker(name), end_marker(name)
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
    if len(pattern.findall(readme)) != 1:
        raise ValueError(f"README must contain exactly one {begin} ... {end} block")
    block = f"{begin}\n{content.strip(chr(10))}\n{end}"
    return pattern.sub(lambda _m: block, readme, count=1)


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def update_readme(root: str | Path = ".", *, readme: str | Path | None = None) -> bool:
    """Regenerate the marked blocks of ``README.md``; returns True when the file changed."""
    base = Path(root)
    readme_path = Path(readme) if readme else base / "README.md"
    original = readme_path.read_text(encoding="utf-8")

    report_path = find_latest_report(base / "reports")
    report = (
        json.loads(report_path.read_text(encoding="utf-8")) if report_path is not None else None
    )
    source = report_path.relative_to(base).as_posix() if report_path else None
    if source:
        source = source[: -len(".json")] + ".md"

    updated = original
    updated = replace_block(updated, EVAL_SUMMARY, render_eval_summary(report, source))
    updated = replace_block(
        updated, DEMO_TRANSCRIPT, render_transcript(_read(base / "docs" / "demo_transcript.md"))
    )
    updated = replace_block(
        updated, AGENT_GRAPH, render_graph(_read(base / "docs" / "agent_graph.mmd"))
    )
    if updated == original:
        return False
    readme_path.write_text(updated, encoding="utf-8", newline="\n")
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Update the marked README blocks.")
    ap.add_argument("--root", default=".", help="repository root (default: current directory)")
    ap.add_argument("--readme", default=None, help="README path (default: <root>/README.md)")
    args = ap.parse_args(argv)
    try:
        changed = update_readme(args.root, readme=args.readme)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"readme_sections: {exc}", file=sys.stderr)
        return 1
    print("README updated" if changed else "README already up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = [
    "AGENT_GRAPH", "BLOCK_NAMES", "DEMO_TRANSCRIPT", "EVAL_SUMMARY", "find_latest_report",
    "render_eval_summary", "render_graph", "render_transcript", "replace_block",
    "update_readme",
]
