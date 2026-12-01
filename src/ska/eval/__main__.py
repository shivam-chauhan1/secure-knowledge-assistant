"""Command-line entry point of the Evaluation_Harness: ``python -m ska.eval``.

Validates the Gold_Set before any request, runs the Evaluation_Run and writes the
report. Exit status 0: the run completed; non-zero: invalid Gold_Set or settings,
a failed attack or extra check (Partial_Evaluation_Report written), or a failed
requested chunking experiment.

Environment: ``EVAL_API_URL``, ``EVAL_MCP_URL``, ``EVAL_GENERAL_KEY``,
``EVAL_FINANCE_KEY``, ``EVAL_HR_KEY``, ``EVAL_INDEX_DIR`` (default ``INDEX_DIR``),
``EVAL_OUTPUT_DIR``, ``KEY_STORE_PATH`` and ``AUDIT_LOG_PATH``; for
``--chunking-experiment`` also ``EVAL_API_CHAPTER_URL``, ``EVAL_MCP_CHAPTER_URL``
and ``EVAL_INDEX_CHAPTER_DIR``.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ska.eval.attacks import CallLedger
from ska.eval.clients import AskClient, McpClient
from ska.eval.experiment import (
    ExperimentError,
    read_containment,
    read_manifest_file,
    run_experiment,
)
from ska.eval.gold import DEFAULT_PATH, GoldSetError, load_gold_set
from ska.eval.runner import TrackedAsk, TrackedMcp, read_leave_policy_version, run_evaluation
from ska.eval.scoring import LatencyRecorder

KEY_NAMES = (("general_key", "GENERAL_KEY"), ("finance_key", "FINANCE_KEY"), ("hr_key", "HR_KEY"))


def _env(env: Mapping[str, str], name: str, default: str | None = None) -> str:
    value = env.get(name) or default
    if not value:
        raise ValueError(f"environment variable {name} is not set")
    return value


def keys_from_eval_env(env: Mapping[str, str]) -> dict[str, str]:
    """Test_Keys from ``EVAL_<NAME>``, falling back to ``<NAME>``."""
    out: dict[str, str] = {}
    for key, var in KEY_NAMES:
        value = env.get(f"EVAL_{var}") or env.get(var)
        if not value:
            raise ValueError(f"environment variable EVAL_{var} is not set")
        out[key] = value
    return out


def run_configuration(
    env: Mapping[str, str], manifest: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Run-configuration fields of Requirement 27.5 from the environment and the manifest."""
    cfg: dict[str, Any] = {}
    try:
        from ska.config import load_config

        app = load_config(env)
        cfg.update(
            llm_provider=app.llm_provider,
            llm_model=app.llm_model,
            embedding_model=app.embedding_model,
            embedding_revision=app.embedding_revision,
            reranker_model=app.reranker_model,
            reranker_revision=app.reranker_revision,
            chunking_strategy=app.chunking_strategy,
            top_k=app.top_k,
            candidate_pool_size=app.candidate_pool_size,
            relevance_threshold=app.relevance_threshold,
        )
    except Exception:  # configuration unreadable here: fall back to raw variables
        for field, var in (
            ("llm_provider", "LLM_PROVIDER"), ("llm_model", "LLM_MODEL"),
            ("embedding_model", "EMBEDDING_MODEL"), ("embedding_revision", "EMBEDDING_REVISION"),
            ("reranker_model", "RERANKER_MODEL"), ("reranker_revision", "RERANKER_REVISION"),
            ("chunking_strategy", "CHUNKING_STRATEGY"), ("top_k", "TOP_K"),
            ("candidate_pool_size", "CANDIDATE_POOL_SIZE"),
            ("relevance_threshold", "RELEVANCE_THRESHOLD"),
        ):
            cfg[field] = env.get(var)
    if manifest is not None:  # what the Index was actually built with wins
        for field, mkey in (
            ("embedding_model", "embedder_id"), ("embedding_revision", "embedder_revision"),
            ("reranker_model", "reranker_id"), ("reranker_revision", "reranker_revision"),
            ("chunking_strategy", "chunking_strategy"),
        ):
            if manifest.get(mkey) is not None:
                cfg[field] = manifest[mkey]
    return cfg


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="ska.eval", description=__doc__.split("\n\n")[0])
    parser.add_argument("--gold", default=str(DEFAULT_PATH), help="path to the Gold_Set file")
    parser.add_argument("--output-dir", default=env.get("EVAL_OUTPUT_DIR") or "reports")
    parser.add_argument("--chunking-experiment", action="store_true",
                        help="also run the chunking experiment (needs the experiment profile)")
    try:
        delay_default = float(env.get("EVAL_ASK_DELAY_S") or 0)
        retries_default = int(env.get("EVAL_ASK_RETRIES") or 0)
    except ValueError as exc:
        print(f"Cannot start the evaluation: invalid EVAL_ASK_DELAY_S or EVAL_ASK_RETRIES: {exc}",
              file=sys.stderr)
        return 1
    parser.add_argument("--ask-delay-s", type=float, default=delay_default,
                        help="seconds to sleep before each POST /ask (env EVAL_ASK_DELAY_S)")
    parser.add_argument("--ask-retries", type=int, default=retries_default,
                        help="retries of a 503 in question measurement and the experiment, "
                             "20 s apart (env EVAL_ASK_RETRIES); attacks never retry")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.ask_delay_s < 0 or args.ask_retries < 0:
        print("Cannot start the evaluation: --ask-delay-s and --ask-retries must be >= 0",
              file=sys.stderr)
        return 1

    # The Gold_Set is validated before any request is sent (Requirement 22.5).
    try:
        gold = load_gold_set(args.gold)
    except GoldSetError as exc:
        print(f"Invalid Gold_Set: {exc}", file=sys.stderr)
        return 1
    try:
        keys = keys_from_eval_env(env)
        api_url = _env(env, "EVAL_API_URL", "http://api:8000")
        mcp_url = _env(env, "EVAL_MCP_URL", "http://mcp:8001")
        index_dir = _env(env, "EVAL_INDEX_DIR", env.get("INDEX_DIR") or "/data/index")
        chapter_dir = _env(env, "EVAL_INDEX_CHAPTER_DIR", "/data/index-chapter")
        chapter_api = _env(env, "EVAL_API_CHAPTER_URL", "http://api-chapter:8000")
        chapter_mcp = _env(env, "EVAL_MCP_CHAPTER_URL", "http://mcp-chapter:8001")
    except ValueError as exc:
        print(f"Cannot start the evaluation: {exc}", file=sys.stderr)
        return 1

    try:
        manifest = read_manifest_file(index_dir)
    except ExperimentError:
        manifest = None
    ledger = CallLedger()
    clients: list[Any] = []
    try:
        ask = AskClient(api_url)
        mcp = McpClient(mcp_url)
        clients += [ask, mcp]
        experiment = None
        if args.chunking_experiment:
            ask_c, mcp_c = AskClient(chapter_api), McpClient(chapter_mcp)
            clients += [ask_c, mcp_c]
            scratch = LatencyRecorder()
            pacing = {"delay_s": args.ask_delay_s, "retries": args.ask_retries}
            t_ask = TrackedAsk(ask, scratch, ledger, "experiment", **pacing)
            t_mcp = TrackedMcp(mcp, scratch, ledger, "experiment")
            t_ask_c = TrackedAsk(ask_c, scratch, ledger, "experiment", **pacing)
            t_mcp_c = TrackedMcp(mcp_c, scratch, ledger, "experiment")

            def experiment() -> dict[str, Any]:
                return run_experiment(
                    gold,
                    subsection_manifest=read_manifest_file(index_dir),
                    chapter_manifest=read_manifest_file(chapter_dir),
                    subsection_stack=(
                        lambda q, k: t_mcp.search_knowledge(q, 5, k),
                        lambda q, k: t_ask.ask(q, k),
                    ),
                    chapter_stack=(
                        lambda q, k: t_mcp_c.search_knowledge(q, 5, k),
                        lambda q, k: t_ask_c.ask(q, k),
                    ),
                    keys=keys,
                    subsection_containment=read_containment(index_dir),
                    chapter_containment=read_containment(chapter_dir),
                    markers=gold.restricted_content_markers,
                )

        result = run_evaluation(
            gold,
            ask,
            mcp,
            keys,
            output_dir=args.output_dir,
            config=run_configuration(env, manifest),
            index_manifest=manifest,
            containment=read_containment(index_dir),
            leave_policy_version=read_leave_policy_version(index_dir),
            key_store_path=env.get("KEY_STORE_PATH") or None,
            audit_log_path=env.get("AUDIT_LOG_PATH") or None,
            chunking_experiment=experiment,
            ledger=ledger,
            ask_delay_s=args.ask_delay_s,
            ask_retries=args.ask_retries,
        )
    finally:
        for c in clients:
            c.close()

    kind = "Partial evaluation report" if result.partial else "Evaluation report"
    print(f"{kind} written to {Path(result.markdown_path)} and {Path(result.json_path)}")
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
