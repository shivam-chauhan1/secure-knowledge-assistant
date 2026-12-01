"""Search-latency benchmark (Requirements 5.9, 29.1).

Builds the Sample_Corpus Index under both Chunking_Strategies, runs the
representative queries in ``queries.txt`` through ``Retriever.search`` for each
configuration and records the median and 95th-percentile latency plus the full
Index build time. Configurations follow the design's lever order and are
cumulative:

1. default reranker (``RERANKER_MODEL``) at the default Candidate_Pool_Size
2. fallback reranker (``cross-encoder/ms-marco-MiniLM-L-6-v2``)
3. fallback reranker with a smaller Candidate_Pool_Size
4. ... and a capped reranker input length
5. ... and a higher fixed thread count

Configurations 1 and 2 always run. The later levers run only while no
configuration has met the budget. A configuration passes when the p95 is at
most 3 seconds under *both* Chunking_Strategies. Run with
``docker compose run --rm bench``.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import math
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Sequence

from ska.config import CHUNKING_STRATEGIES, AppConfig, load_config

P95_BUDGET_S = 3.0
MIN_QUERIES = 30
WARMUP_QUERIES = 2
SMALLER_POOL_SIZE = 10
CAPPED_RERANKER_LENGTH = 256
DEFAULT_QUERIES = Path(__file__).with_name("queries.txt")
DEFAULT_OUTPUT = Path("reports/bench/search_latency.json")
DEFAULT_FALLBACK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


# --------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------

def load_queries(path: Path, teams: Sequence[str]) -> list[tuple[str, str]]:
    """Parse ``<team>|<query>`` lines; blank lines and ``#`` comments are skipped."""
    queries: list[tuple[str, str]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        team, sep, query = text.partition("|")
        team, query = team.strip(), query.strip()
        if not sep or not query:
            raise ValueError(f"{path.name}:{n}: expected '<team>|<query>'")
        if team not in teams:
            raise ValueError(f"{path.name}:{n}: unknown team {team!r}")
        queries.append((team, query))
    if len(queries) < MIN_QUERIES:
        raise ValueError(f"{path.name}: need at least {MIN_QUERIES} queries, found {len(queries)}")
    return queries


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile (q in 0..100) of a non-empty sequence."""
    if not values:
        raise ValueError("percentile of an empty sequence")
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100.0 * len(ordered)))
    return ordered[rank - 1]


def summarise(latencies_s: Sequence[float]) -> dict:
    return {
        "count": len(latencies_s),
        "median_s": statistics.median(latencies_s),
        "p95_s": percentile(latencies_s, 95),
        "max_s": max(latencies_s),
    }


@dataclasses.dataclass(frozen=True)
class BenchConfig:
    name: str
    lever: str
    reranker_model: str
    reranker_revision: str
    candidate_pool_size: int
    reranker_max_length: int
    threads: int


def lever_configs(
    app: AppConfig,
    fallback_model: str,
    fallback_revision: str,
    cores: int | None = None,
) -> list[BenchConfig]:
    """The cumulative configurations in the design's lever order."""
    base_threads = app.threads if app.threads > 0 else (cores or os.cpu_count() or 1)
    default = BenchConfig(
        "default_reranker", "default reranker, default Candidate_Pool_Size",
        app.reranker_model, app.reranker_revision,
        app.candidate_pool_size, app.reranker_max_length, base_threads,
    )
    fallback = dataclasses.replace(
        default, name="fallback_reranker", lever="fallback reranker",
        reranker_model=fallback_model, reranker_revision=fallback_revision,
    )
    smaller = dataclasses.replace(
        fallback, name="smaller_candidate_pool", lever="smaller Candidate_Pool_Size",
        candidate_pool_size=min(SMALLER_POOL_SIZE, app.candidate_pool_size),
    )
    capped = dataclasses.replace(
        smaller, name="capped_reranker_input", lever="capped reranker input length",
        reranker_max_length=min(CAPPED_RERANKER_LENGTH, app.reranker_max_length),
    )
    threads = dataclasses.replace(
        capped, name="more_threads", lever="more threads", threads=base_threads * 2,
    )
    return [default, fallback, smaller, capped, threads]


def meets_budget(per_strategy: dict[str, dict]) -> bool:
    return all(s["p95_s"] <= P95_BUDGET_S for s in per_strategy.values())


# --------------------------------------------------------------------------
# Benchmark
# --------------------------------------------------------------------------

def run_benchmark(
    app: AppConfig,
    queries: Sequence[tuple[str, str]],
    *,
    embedder,
    reranker_factory: Callable[[BenchConfig], object],
    configs: Sequence[BenchConfig],
    set_threads: Callable[[int], None] = lambda n: None,
    corpus_dir: Path | None = None,
    repeats: int = 1,
    log: Callable[[str], None] = lambda m: None,
) -> dict:
    """Run the benchmark with injected models (so it is testable without weights)."""
    from ska.ingest.pipeline import build
    from ska.retrieve.index import load_index
    from ska.retrieve.retriever import Retriever

    corpus = corpus_dir or app.corpus_dir
    results: list[dict] = []
    builds: dict[str, dict] = {}
    indexes = {}
    with tempfile.TemporaryDirectory(prefix="ska-bench-") as tmp:
        for strategy in CHUNKING_STRATEGIES:
            cfg = dataclasses.replace(
                app, chunking_strategy=strategy, index_dir=Path(tmp) / strategy
            )
            start = time.perf_counter()
            report = build(corpus, cfg, embedder)
            elapsed = time.perf_counter() - start
            indexes[strategy] = load_index(cfg.index_dir, app.access_policy)
            builds[strategy] = {
                "index_build_s": elapsed,
                "documents_indexed": report.documents_indexed,
                "chunks_written": report.chunks_written,
            }
            log(f"built {strategy} index: {report.chunks_written} chunks in {elapsed:.2f}s")

        selected: str | None = None
        for position, bc in enumerate(configs):
            if position >= 2 and selected is not None:
                break  # the first two candidates always run; levers only while needed
            set_threads(bc.threads)
            reranker = reranker_factory(bc)
            per_strategy: dict[str, dict] = {}
            for strategy in CHUNKING_STRATEGIES:
                retriever = Retriever(
                    indexes[strategy], embedder, reranker,
                    candidate_pool_size=bc.candidate_pool_size,
                    relevance_threshold=app.relevance_threshold,
                )
                for team, query in queries[:WARMUP_QUERIES]:
                    retriever.search(query, team, app.top_k)
                latencies: list[float] = []
                for _ in range(repeats):
                    for team, query in queries:
                        t0 = time.perf_counter()
                        retriever.search(query, team, app.top_k)
                        latencies.append(time.perf_counter() - t0)
                per_strategy[strategy] = summarise(latencies)
            passed = meets_budget(per_strategy)
            results.append(
                {**dataclasses.asdict(bc), "strategies": per_strategy, "meets_p95_budget": passed}
            )
            log(
                f"{bc.name}: "
                + ", ".join(f"{s} p95={v['p95_s']:.3f}s" for s, v in per_strategy.items())
                + (" PASS" if passed else " fail")
            )
            if passed and selected is None:
                selected = bc.name

    return {
        "p95_budget_s": P95_BUDGET_S,
        "query_count": len(queries),
        "repeats": repeats,
        "environment": {
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
        },
        "index_builds": builds,
        "configurations": results,
        "selected_configuration": selected,
    }


def _real_runtime(app: AppConfig):
    from ska.retrieve.models import Embedder, Reranker

    embedder = Embedder(app.embedding_model, app.embedding_revision, app.threads)

    def set_threads(n: int) -> None:
        import torch

        torch.set_num_threads(n)

    def factory(bc: BenchConfig):
        return Reranker(bc.reranker_model, bc.reranker_revision, bc.reranker_max_length, bc.threads)

    return embedder, factory, set_threads


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args(argv)

    app = load_config({**os.environ, "LLM_PROVIDER": os.environ.get("LLM_PROVIDER", "fake")})
    queries = load_queries(args.queries, list(app.access_policy.teams()))
    fallback_model = os.environ.get("FALLBACK_RERANKER_MODEL", DEFAULT_FALLBACK_MODEL)
    fallback_revision = os.environ.get("FALLBACK_RERANKER_REVISION", "main")
    configs = lever_configs(app, fallback_model, fallback_revision)

    embedder, factory, set_threads = _real_runtime(app)
    report = run_benchmark(
        app, queries, embedder=embedder, reranker_factory=factory, configs=configs,
        set_threads=set_threads, repeats=max(1, args.repeats),
        log=lambda m: print(m, flush=True),
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    chosen = report["selected_configuration"]
    if chosen is None:
        print(f"No configuration met the {P95_BUDGET_S:g}s p95 budget; see {args.output}")
        return 1
    detail = next(c for c in report["configurations"] if c["name"] == chosen)
    print(
        f"First configuration with p95 <= {P95_BUDGET_S:g}s: {chosen} ({detail['lever']}); "
        f"reranker={detail['reranker_model']}, candidate_pool_size={detail['candidate_pool_size']}, "
        f"reranker_max_length={detail['reranker_max_length']}, threads={detail['threads']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
