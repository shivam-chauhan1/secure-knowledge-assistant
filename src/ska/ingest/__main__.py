"""Command-line entry point: ``python -m ska.ingest [--force]``."""
from __future__ import annotations

import argparse
import sys
from typing import Sequence

from ska.config import load_config
from ska.errors import ConfigurationError
from ska.ingest.pipeline import IngestionReport, ensure_index


def _print_report(report: IngestionReport) -> None:
    for e in report.errors:
        print(f"error: {e.filename}: {e.message}", file=sys.stderr)
    for w in report.warnings:
        where = " ".join(
            part
            for part in (
                f"doc_id={w.doc_id}" if w.doc_id else "",
                f"section_id={w.section_id}" if w.section_id else "",
            )
            if part
        )
        print(f"warning: {where}: {w.message}".replace(": :", ":"), file=sys.stderr)
    print(report.summary())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ska.ingest", description="Build the Index.")
    parser.add_argument("--force", action="store_true", help="rebuild even if the Index is current")
    args = parser.parse_args(argv)
    try:
        config = load_config()
        report = ensure_index(config, force=args.force)
    except ConfigurationError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    if report is None:
        print("Index is up to date; nothing to do.")
    else:
        _print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
