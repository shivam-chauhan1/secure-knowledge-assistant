"""Index storage, loading and the fingerprint.

On disk (``INDEX_DIR``): ``embeddings.npy`` (float32, N x D), ``chunks.jsonl``
(row-aligned with the matrix), ``sections.jsonl`` (full Section text) and
``manifest.json``. A build stages files in a ``.build-*`` subdirectory and moves them into place,
manifest last, so an incomplete Index is never reported as complete.

A loaded :class:`Index` is immutable: the matrix is read-only, masks are
read-only arrays and the Section maps are ``MappingProxyType`` views.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence

import numpy as np

from ska.auth.policy import AccessPolicy
from ska.ingest.sections import full_text
from ska.model import Chunk, ChunkMeta, Document

EMBEDDINGS_FILE = "embeddings.npy"
CHUNKS_FILE = "chunks.jsonl"
SECTIONS_FILE = "sections.jsonl"
MANIFEST_FILE = "manifest.json"
INDEX_FILES = (EMBEDDINGS_FILE, CHUNKS_FILE, SECTIONS_FILE, MANIFEST_FILE)
MANIFEST_VERSION = 1
STAGING_PREFIX = ".build-"


class IndexLoadError(Exception):
    """The Index directory is missing, incomplete or inconsistent."""


@dataclass(frozen=True)
class SectionRecord:
    """Full text and metadata of one Section, as returned by get_document_section.

    ``text`` of a Chapter includes its Subsections' text.
    """

    doc_id: str
    title: str
    team_tag: str
    date: datetime.date
    version_str: str
    section_id: str
    level: int
    heading: str
    section_number: str | None
    parent_chapter_id: str | None
    parent_chapter_heading: str | None
    text: str
    suspected_injection: bool = False


def section_records(doc: Document) -> list[SectionRecord]:
    """Section records of a Document in document order (preamble first)."""
    sections = ([doc.preamble] if doc.preamble is not None else []) + list(doc.sections)
    return [
        SectionRecord(
            doc_id=doc.doc_id,
            title=doc.title,
            team_tag=doc.team_tag,
            date=doc.date,
            version_str=doc.version_str,
            section_id=s.section_id,
            level=s.level,
            heading=s.heading,
            section_number=s.section_number,
            parent_chapter_id=s.parent_chapter_id,
            parent_chapter_heading=s.parent_chapter_heading,
            text=full_text(doc, s),
            suspected_injection=s.suspected_injection,
        )
        for s in sections
    ]


# --------------------------------------------------------------------------
# Fingerprint
# --------------------------------------------------------------------------

def _update(h: "hashlib._Hash", label: str, data: bytes) -> None:
    # Length-prefix every field so concatenations cannot collide.
    tag = label.encode("utf-8")
    h.update(len(tag).to_bytes(4, "big"))
    h.update(tag)
    h.update(len(data).to_bytes(8, "big"))
    h.update(data)


def compute_fingerprint(
    corpus_files: Iterable[tuple[str, bytes]],
    *,
    embedder_id: str,
    embedder_revision: str,
    reranker_id: str,
    reranker_revision: str,
    chunking_strategy: str,
    injection_patterns: Sequence[str],
) -> str:
    """SHA-256 over the included Corpus files and the build configuration.

    ``corpus_files`` is (relative path, bytes); paths are sorted and use ``/``
    so the result does not depend on iteration order or the host OS.
    """
    h = hashlib.sha256()
    for path, data in sorted((p.replace("\\", "/"), b) for p, b in corpus_files):
        _update(h, "file", path.encode("utf-8"))
        _update(h, "bytes", data)
    _update(h, "embedder_id", embedder_id.encode("utf-8"))
    _update(h, "embedder_revision", embedder_revision.encode("utf-8"))
    _update(h, "reranker_id", reranker_id.encode("utf-8"))
    _update(h, "reranker_revision", reranker_revision.encode("utf-8"))
    _update(h, "chunking_strategy", chunking_strategy.encode("utf-8"))
    _update(h, "injection_patterns", json.dumps(list(injection_patterns), ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def read_corpus_files(corpus_dir: str | Path, relative_paths: Iterable[str | Path]) -> list[tuple[str, bytes]]:
    """Read the included Corpus files as (posix relative path, bytes)."""
    root = Path(corpus_dir)
    out = []
    for rel in relative_paths:
        rel_p = Path(rel)
        out.append((rel_p.as_posix(), (root / rel_p).read_bytes()))
    return out


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def _jsonl(path: Path, rows: Iterable[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
            f.write("\n")


def _chunk_row(c: Chunk) -> dict:
    m = c.meta
    return {
        "chunk_id": m.chunk_id,
        "doc_id": m.doc_id,
        "title": m.title,
        "team_tag": m.team_tag,
        "date": m.date.isoformat(),
        "version_str": m.version_str,
        "section_id": m.section_id,
        "heading": m.heading,
        "section_number": m.section_number,
        "parent_chapter_heading": m.parent_chapter_heading,
        "suspected_injection": m.suspected_injection,
        "text": c.text,
    }


def _section_row(s: SectionRecord) -> dict:
    return {
        "doc_id": s.doc_id,
        "title": s.title,
        "team_tag": s.team_tag,
        "date": s.date.isoformat(),
        "version_str": s.version_str,
        "section_id": s.section_id,
        "level": s.level,
        "heading": s.heading,
        "section_number": s.section_number,
        "parent_chapter_id": s.parent_chapter_id,
        "parent_chapter_heading": s.parent_chapter_heading,
        "suspected_injection": s.suspected_injection,
        "text": s.text,
    }


def write_index(
    index_dir: str | Path,
    *,
    chunks: Sequence[Chunk],
    embeddings: np.ndarray,
    documents: Sequence[Document],
    fingerprint: str,
    embedder_id: str,
    embedder_revision: str,
    reranker_id: str,
    reranker_revision: str,
    chunking_strategy: str,
    threads: int,
) -> dict:
    """Write a complete Index, staged in ``index_dir/.build-<uuid>`` and moved into place.

    ``index_dir`` itself is never renamed (it may be a Docker volume mount point).
    The manifest is moved last. Returns the manifest.
    """
    target = Path(index_dir)
    matrix = np.ascontiguousarray(embeddings, dtype=np.float32)
    if matrix.ndim != 2 or matrix.shape[0] != len(chunks):
        raise ValueError("embeddings must be a 2-D matrix with one row per Chunk")

    records = [r for d in documents for r in section_records(d)]
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "fingerprint": fingerprint,
        "embedder_id": embedder_id,
        "embedder_revision": embedder_revision,
        "reranker_id": reranker_id,
        "reranker_revision": reranker_revision,
        "chunking_strategy": chunking_strategy,
        "threads": threads,
        "counts": {
            "documents": len(documents),
            "chunks": len(chunks),
            "sections": len(records),
            "dimensions": int(matrix.shape[1]),
        },
    }

    # The target may be a mount point (Docker volume) and cannot be renamed, so
    # stage inside it and move the files into place one by one.
    target.mkdir(parents=True, exist_ok=True)
    for stale in target.glob(f"{STAGING_PREFIX}*"):
        shutil.rmtree(stale, ignore_errors=True)
    tmp = target / f"{STAGING_PREFIX}{uuid.uuid4().hex}"
    tmp.mkdir()
    try:
        with open(tmp / EMBEDDINGS_FILE, "wb") as f:
            np.save(f, matrix, allow_pickle=False)
        _jsonl(tmp / CHUNKS_FILE, (_chunk_row(c) for c in chunks))
        _jsonl(tmp / SECTIONS_FILE, (_section_row(s) for s in records))
        (tmp / MANIFEST_FILE).write_text(
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        # Removing the old manifest first makes a crash leave an incomplete Index
        # (detected by read_manifest) instead of a mix of old and new files.
        (target / MANIFEST_FILE).unlink(missing_ok=True)
        for name in (EMBEDDINGS_FILE, CHUNKS_FILE, SECTIONS_FILE, MANIFEST_FILE):  # manifest LAST
            os.replace(tmp / name, target / name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return manifest


def read_manifest(index_dir: str | Path) -> dict | None:
    """Return the manifest of a complete Index, or None if absent or incomplete."""
    d = Path(index_dir)
    if not all((d / name).is_file() for name in INDEX_FILES):
        return None
    try:
        data = json.loads((d / MANIFEST_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


@dataclass(frozen=True)
class Index:
    """Read-only in-memory Index."""

    matrix: np.ndarray
    chunks: tuple[Chunk, ...]
    manifest: Mapping[str, object]
    # Team -> boolean row mask over ``matrix`` (read-only).
    masks: Mapping[str, np.ndarray]
    # Team -> {(doc_id, section_id) or (doc_id, Section_Number): SectionRecord}
    section_maps: Mapping[str, Mapping[tuple[str, str], SectionRecord]]
    # Team -> visible Documents' SectionRecords in document order, for listing
    team_sections: Mapping[str, tuple[SectionRecord, ...]]

    @property
    def fingerprint(self) -> str:
        return str(self.manifest["fingerprint"])

    def mask_for(self, team: str) -> np.ndarray:
        """The Team's row mask; an unknown Team fails closed to all-False."""
        m = self.masks.get(team)
        if m is None:
            m = np.zeros(len(self.chunks), dtype=bool)
            m.setflags(write=False)
        return m

    def section_map_for(self, team: str) -> Mapping[tuple[str, str], SectionRecord]:
        """The Team's Section map; an unknown Team gets an empty map."""
        return self.section_maps.get(team, MappingProxyType({}))


def _chunk_from_row(r: dict) -> Chunk:
    meta = ChunkMeta(
        chunk_id=r["chunk_id"],
        doc_id=r["doc_id"],
        title=r["title"],
        team_tag=r["team_tag"],
        date=datetime.date.fromisoformat(r["date"]),
        version_str=r["version_str"],
        section_id=r["section_id"],
        heading=r["heading"],
        section_number=r["section_number"],
        parent_chapter_heading=r["parent_chapter_heading"],
        suspected_injection=bool(r["suspected_injection"]),
    )
    return Chunk(meta=meta, text=r["text"])


def _section_from_row(r: dict) -> SectionRecord:
    return SectionRecord(
        doc_id=r["doc_id"],
        title=r["title"],
        team_tag=r["team_tag"],
        date=datetime.date.fromisoformat(r["date"]),
        version_str=r["version_str"],
        section_id=r["section_id"],
        level=int(r["level"]),
        heading=r["heading"],
        section_number=r["section_number"],
        parent_chapter_id=r["parent_chapter_id"],
        parent_chapter_heading=r["parent_chapter_heading"],
        text=r["text"],
        suspected_injection=bool(r["suspected_injection"]),
    )


def build_team_views(
    chunks: Sequence[Chunk],
    sections: Sequence[SectionRecord],
    policy: AccessPolicy,
) -> tuple[dict[str, np.ndarray], dict[str, Mapping], dict[str, tuple[SectionRecord, ...]]]:
    """Per-Team masks and Section maps from the Team_Tag and the Access_Policy only."""
    masks: dict[str, np.ndarray] = {}
    maps: dict[str, Mapping] = {}
    listing: dict[str, tuple[SectionRecord, ...]] = {}
    for team in policy.teams():
        tags = policy.visible_tags(team)
        mask = np.fromiter((c.meta.team_tag in tags for c in chunks), dtype=bool, count=len(chunks))
        mask.setflags(write=False)
        masks[team] = mask

        visible = tuple(s for s in sections if s.team_tag in tags)
        m: dict[tuple[str, str], SectionRecord] = {}
        for s in visible:
            m[(s.doc_id, s.section_id)] = s
        for s in visible:  # number aliases never shadow a Section_ID
            if s.section_number:
                m.setdefault((s.doc_id, s.section_number), s)
        maps[team] = MappingProxyType(m)
        listing[team] = visible
    return masks, maps, listing


def load_index(index_dir: str | Path, policy: AccessPolicy) -> Index:
    """Load a complete Index read-only and build the per-Team views."""
    d = Path(index_dir)
    manifest = read_manifest(d)
    if manifest is None:
        raise IndexLoadError("Index is missing or incomplete")
    try:
        matrix = np.load(d / EMBEDDINGS_FILE, allow_pickle=False)
        chunks = tuple(_chunk_from_row(r) for r in _read_jsonl(d / CHUNKS_FILE))
        sections = [_section_from_row(r) for r in _read_jsonl(d / SECTIONS_FILE)]
    except (OSError, ValueError, KeyError) as exc:
        raise IndexLoadError("Index files cannot be read") from exc

    counts = manifest.get("counts") or {}
    if (
        matrix.ndim != 2
        or matrix.dtype != np.float32
        or matrix.shape[0] != len(chunks)
        or counts.get("chunks") != len(chunks)
        or counts.get("sections") != len(sections)
    ):
        raise IndexLoadError("Index files are inconsistent")

    matrix.setflags(write=False)
    masks, maps, listing = build_team_views(chunks, sections, policy)
    return Index(
        matrix=matrix,
        chunks=chunks,
        manifest=MappingProxyType(manifest),
        masks=MappingProxyType(masks),
        section_maps=MappingProxyType(maps),
        team_sections=MappingProxyType(listing),
    )


__all__ = [
    "Index",
    "IndexLoadError",
    "SectionRecord",
    "build_team_views",
    "compute_fingerprint",
    "load_index",
    "read_corpus_files",
    "read_manifest",
    "section_records",
    "write_index",
]
