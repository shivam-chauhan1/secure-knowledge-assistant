"""Ingestion_Pipeline: Corpus_Directory -> Index (Requirements 1.7, 1.11, 3.9, 4.5, 5, 18.2)."""
from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Sequence

import numpy as np

from ska.config import AppConfig
from ska.errors import ConfigurationError
from ska.ingest.chunker import chunk_document
from ska.ingest.parser import parse
from ska.ingest.sections import full_text
from ska.ingest.versions import resolve_versions
from ska.model import Chunk, Document, IngestionError, IngestionWarning, Section
from ska.protocols import EmbedderProtocol
from ska.retrieve.index import (
    compute_fingerprint,
    read_corpus_files,
    read_manifest,
    write_index,
)

EMBED_BATCH_SIZE = 32
LOCK_POLL_S = 0.2
_TOKEN_RE = re.compile(r"\w+|[^\w\s]")
_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class IngestionReport:
    documents_indexed: int = 0
    superseded_excluded: int = 0
    files_rejected: int = 0
    chunks_written: int = 0
    errors: tuple[IngestionError, ...] = ()
    warnings: tuple[IngestionWarning, ...] = ()

    def summary(self) -> str:
        return (
            f"documents indexed: {self.documents_indexed}\n"
            f"superseded versions excluded: {self.superseded_excluded}\n"
            f"files rejected: {self.files_rejected}\n"
            f"chunks written: {self.chunks_written}"
        )


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def discover_files(corpus_dir: Path, exclusion_list: Sequence[str]) -> list[Path]:
    """Relative paths of ``.md`` files in the tree, minus excluded names, sorted."""
    if not corpus_dir.is_dir():
        raise ConfigurationError("Corpus directory does not exist or is not a directory")
    excluded = set(exclusion_list)
    found = [
        p.relative_to(corpus_dir)
        for p in corpus_dir.rglob("*")
        if p.is_file() and p.suffix == ".md" and p.name not in excluded
    ]
    return sorted(found, key=lambda p: p.as_posix())


def _normalise(text: str) -> str:
    return _SPACE_RE.sub(" ", text).casefold()


def matches_injection(text: str, patterns: Sequence[str]) -> bool:
    """Case-insensitive, whitespace-insensitive substring match against any pattern."""
    haystack = _normalise(text)
    return any(p and _normalise(p) in haystack for p in patterns)


def estimate_length(text: str) -> int:
    """Approximate token count (words and punctuation marks)."""
    return len(_TOKEN_RE.findall(text))


def _flag_document(
    doc: Document, patterns: Sequence[str]
) -> tuple[Document, list[IngestionWarning]]:
    """Set Section.suspected_injection; a Chapter is flagged on its full text."""
    warnings: list[IngestionWarning] = []

    def flag(s: Section) -> Section:
        own = matches_injection(s.text, patterns)
        flagged = own or (s.level == 2 and matches_injection(full_text(doc, s), patterns))
        if own:
            warnings.append(
                IngestionWarning(
                    message="suspected prompt injection in section",
                    doc_id=doc.doc_id,
                    section_id=s.section_id,
                )
            )
        return dataclasses.replace(s, suspected_injection=flagged) if flagged else s

    preamble = flag(doc.preamble) if doc.preamble is not None else None
    sections = tuple(flag(s) for s in doc.sections)
    return dataclasses.replace(doc, preamble=preamble, sections=sections), warnings


def _flag_chunk(chunk: Chunk, patterns: Sequence[str]) -> Chunk:
    flagged = matches_injection(chunk.text, patterns)
    if flagged == chunk.meta.suspected_injection:
        return chunk
    return Chunk(meta=dataclasses.replace(chunk.meta, suspected_injection=flagged), text=chunk.text)


def _embed(embedder: EmbedderProtocol, texts: Sequence[str]) -> np.ndarray:
    if not texts:
        return np.asarray(embedder.encode([]), dtype=np.float32)
    parts = [
        np.asarray(embedder.encode(texts[i : i + EMBED_BATCH_SIZE]), dtype=np.float32)
        for i in range(0, len(texts), EMBED_BATCH_SIZE)
    ]
    return np.vstack(parts)


def _fingerprint(
    config: AppConfig, files: list[tuple[str, bytes]], embedder_id: str, embedder_revision: str
) -> str:
    return compute_fingerprint(
        files,
        embedder_id=embedder_id,
        embedder_revision=embedder_revision,
        reranker_id=config.reranker_model,
        reranker_revision=config.reranker_revision,
        chunking_strategy=config.chunking_strategy,
        injection_patterns=config.injection_patterns,
    )


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def build(
    corpus_dir: str | Path, config: AppConfig, embedder: EmbedderProtocol
) -> IngestionReport:
    """Build the Index from ``corpus_dir`` and return the report.

    Rejected files never stop the run. After it, the Index holds exactly the
    Chunks of the Current_Versions read in this run.
    """
    root = Path(corpus_dir)
    rel_paths = discover_files(root, config.exclusion_list)
    files = read_corpus_files(root, rel_paths)
    team_tags = config.access_policy.team_tags()

    errors: list[IngestionError] = []
    parsed: list[tuple[str, Document]] = []
    for name, raw in files:
        result = parse(raw, name, team_tags)
        if isinstance(result, Document):
            parsed.append((name, result))
        else:
            errors.extend(result)

    resolution = resolve_versions(parsed)
    errors.extend(resolution.errors)

    warnings: list[IngestionWarning] = []
    documents: list[Document] = []
    chunks: list[Chunk] = []
    max_len = embedder.max_input_length
    for _, doc in resolution.current:
        doc, doc_warnings = _flag_document(doc, config.injection_patterns)
        warnings.extend(doc_warnings)
        documents.append(doc)
        warned = {w.section_id for w in doc_warnings}
        for chunk in chunk_document(doc, config.chunking_strategy):
            chunk = _flag_chunk(chunk, config.injection_patterns)
            m = chunk.meta
            if m.suspected_injection and m.section_id not in warned:
                warned.add(m.section_id)
                warnings.append(
                    IngestionWarning(
                        message="suspected prompt injection in chunk",
                        doc_id=m.doc_id,
                        section_id=m.section_id,
                    )
                )
            length = estimate_length(chunk.text)
            if length > max_len:
                warnings.append(
                    IngestionWarning(
                        message=(
                            f"chunk exceeds the embedder max input length "
                            f"({length} > {max_len}); the excess is truncated"
                        ),
                        doc_id=m.doc_id,
                        section_id=m.section_id,
                        length=length,
                    )
                )
            chunks.append(chunk)

    embeddings = _embed(embedder, [c.text for c in chunks])
    fingerprint = _fingerprint(config, files, embedder.model_id, embedder.revision)
    write_index(
        config.index_dir,
        chunks=chunks,
        embeddings=embeddings,
        documents=documents,
        fingerprint=fingerprint,
        embedder_id=embedder.model_id,
        embedder_revision=embedder.revision,
        reranker_id=config.reranker_model,
        reranker_revision=config.reranker_revision,
        chunking_strategy=config.chunking_strategy,
        threads=config.threads,
    )
    return IngestionReport(
        documents_indexed=len(documents),
        superseded_excluded=len(resolution.superseded),
        files_rejected=len({e.filename for e in errors}),
        chunks_written=len(chunks),
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


# --------------------------------------------------------------------------
# ensure_index with a lock on the Index volume
# --------------------------------------------------------------------------

@contextlib.contextmanager
def _index_lock(index_dir: Path, timeout_s: float | None = None) -> Iterator[None]:
    """Exclusive advisory lock held next to the Index directory (same volume)."""
    index_dir.parent.mkdir(parents=True, exist_ok=True)
    lock_path = index_dir.parent / f".{index_dir.name}.lock"
    with open(lock_path, "a+b") as f:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            deadline = None if timeout_s is None else time.monotonic() + timeout_s
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if deadline is not None and time.monotonic() > deadline:
                        raise TimeoutError("timed out waiting for the Index lock") from None
                    time.sleep(LOCK_POLL_S)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _is_current(config: AppConfig, embedder_id: str, embedder_revision: str) -> bool:
    manifest = read_manifest(config.index_dir)
    if manifest is None:
        return False
    root = Path(config.corpus_dir)
    files = read_corpus_files(root, discover_files(root, config.exclusion_list))
    return manifest.get("fingerprint") == _fingerprint(
        config, files, embedder_id, embedder_revision
    )


def ensure_index(
    config: AppConfig, embedder: EmbedderProtocol | None = None, *, force: bool = False
) -> IngestionReport | None:
    """Build the Index if it is missing or its fingerprint differs.

    Returns the report of the build, or None when the Index was already current.
    An exclusive lock on the Index volume serialises concurrent callers; a caller
    that waited re-checks and finds the Index built by the other one. If no
    ``embedder`` is given, the configured model is loaded only when a build is needed.
    """
    index_dir = Path(config.index_dir)

    def ids() -> tuple[str, str]:
        if embedder is not None:
            return embedder.model_id, embedder.revision
        return config.embedding_model, config.embedding_revision

    if not force and _is_current(config, *ids()):
        return None
    with _index_lock(index_dir):
        if not force and _is_current(config, *ids()):
            return None
        active = embedder
        if active is None:
            from ska.retrieve.models import Embedder

            active = Embedder(config.embedding_model, config.embedding_revision, config.threads)
        return build(config.corpus_dir, config, active)
