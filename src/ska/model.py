"""Core immutable data models shared by every layer of the assistant."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from enum import Enum

CITATION_SEPARATOR = " \u203a "  # " › "


class Outcome(str, Enum):
    """Result category recorded in an Audit_Entry."""

    ANSWERED = "answered"
    REFUSED = "refused"
    RESULTS = "results"
    NOT_FOUND = "not_found"
    LISTED = "listed"
    SECTION_RETURNED = "section_returned"
    UNAUTHORIZED = "unauthorized"
    INVALID_REQUEST = "invalid_request"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


@dataclass(frozen=True)
class Section:
    section_id: str  # unique within the Document
    level: int  # 1 = preamble/title, 2 = Chapter, 3 = Subsection
    heading: str
    section_number: str | None
    parent_chapter_id: str | None
    parent_chapter_heading: str | None
    text: str
    suspected_injection: bool = False


@dataclass(frozen=True)
class Document:
    doc_id: str
    title: str
    team_tag: str
    date: datetime.date
    version: tuple[int, ...]
    version_str: str
    optional_meta: dict[str, str] = field(default_factory=dict, hash=False, compare=True)
    preamble: Section | None = None
    sections: tuple[Section, ...] = ()


@dataclass(frozen=True)
class ChunkMeta:
    chunk_id: str  # f"{doc_id}::{section_id}::{strategy}"
    doc_id: str
    title: str
    team_tag: str
    date: datetime.date
    version_str: str
    section_id: str
    heading: str
    section_number: str | None
    parent_chapter_heading: str | None
    suspected_injection: bool = False


@dataclass(frozen=True)
class Chunk:
    meta: ChunkMeta
    text: str


@dataclass(frozen=True)
class RetrievedChunk:
    meta: ChunkMeta
    rerank_score: float
    text: str


def build_citation_label(
    title: str,
    heading: str,
    parent_chapter_heading: str | None = None,
) -> str:
    """Join title, parent Chapter heading (Subsections only) and heading with " › ".

    Consecutive duplicates are dropped so a preamble, whose heading is the
    Document title, yields just the title.
    """
    parts: list[str] = [title]
    for part in (parent_chapter_heading, heading):
        if part and part != parts[-1]:
            parts.append(part)
    return CITATION_SEPARATOR.join(parts)


@dataclass(frozen=True)
class Citation:
    doc_id: str
    title: str
    version: str
    section_id: str
    heading: str
    section_number: str | None
    parent_chapter_heading: str | None
    label: str

    @classmethod
    def build(
        cls,
        *,
        doc_id: str,
        title: str,
        version: str,
        section_id: str,
        heading: str,
        section_number: str | None = None,
        parent_chapter_heading: str | None = None,
    ) -> "Citation":
        return cls(
            doc_id=doc_id,
            title=title,
            version=version,
            section_id=section_id,
            heading=heading,
            section_number=section_number,
            parent_chapter_heading=parent_chapter_heading,
            label=build_citation_label(title, heading, parent_chapter_heading),
        )

    @classmethod
    def from_meta(cls, meta: ChunkMeta) -> "Citation":
        return cls.build(
            doc_id=meta.doc_id,
            title=meta.title,
            version=meta.version_str,
            section_id=meta.section_id,
            heading=meta.heading,
            section_number=meta.section_number,
            parent_chapter_heading=meta.parent_chapter_heading,
        )


@dataclass(frozen=True)
class AuditEntry:
    timestamp: str  # UTC ISO 8601
    request_id: str
    origin: str  # "client" | "agent"
    team: str  # Team or "unauthenticated"
    key_name: str  # or ""
    tool: str
    query: str
    outcome: str  # Outcome value
    duration_ms: int
    num_results: int
    result_refs: tuple[tuple[str, str], ...] = ()  # (doc_id, section_id)


@dataclass(frozen=True)
class KeyRecord:
    name: str
    key_hash: str
    team: str
    status: str  # "active" | "revoked"
    created_at: str


@dataclass(frozen=True)
class IngestionError:
    filename: str
    message: str


@dataclass(frozen=True)
class IngestionWarning:
    message: str
    doc_id: str | None = None
    section_id: str | None = None
    filename: str | None = None
    length: int | None = None
