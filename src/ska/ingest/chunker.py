"""Split a Document into Chunks under the configured Chunking_Strategy."""
from __future__ import annotations

from ska.config import CHAPTER_STRATEGY, CHUNKING_STRATEGIES, SUBSECTION_STRATEGY
from ska.ingest.sections import full_text
from ska.model import Chunk, ChunkMeta, Document, Section

PRE_SUFFIX = "pre1"


def _meta(doc: Document, section: Section, strategy: str, suffix: str = "") -> ChunkMeta:
    chunk_id = f"{doc.doc_id}::{section.section_id}::{strategy}"
    if suffix:
        chunk_id += f"::{suffix}"
    return ChunkMeta(
        chunk_id=chunk_id,
        doc_id=doc.doc_id,
        title=doc.title,
        team_tag=doc.team_tag,
        date=doc.date,
        version_str=doc.version_str,
        section_id=section.section_id,
        heading=section.heading,
        section_number=section.section_number,
        parent_chapter_heading=section.parent_chapter_heading,
        suspected_injection=section.suspected_injection,
    )


def chunk_document(doc: Document, strategy: str = SUBSECTION_STRATEGY) -> list[Chunk]:
    """Return the Chunks of ``doc`` in document order.

    Subsection_Strategy: one Chunk per Subsection, one per Chapter without
    Subsections, and one (``::pre1``) for Chapter text before its first Subsection.
    Chapter_Strategy: one Chunk per Chapter including its Subsections.
    Both: one Chunk for the Preamble. Chunks with no text are not created.
    """
    if strategy not in CHUNKING_STRATEGIES:
        raise ValueError(f"unknown chunking strategy: {strategy!r}")

    chunks: list[Chunk] = []

    def add(meta: ChunkMeta, text: str) -> None:
        if text.strip():
            chunks.append(Chunk(meta=meta, text=text))

    if doc.preamble is not None:
        add(_meta(doc, doc.preamble, strategy), doc.preamble.text)

    chapters_with_subs = {
        s.parent_chapter_id for s in doc.sections if s.level == 3 and s.parent_chapter_id
    }
    for section in doc.sections:
        if strategy == CHAPTER_STRATEGY:
            if section.level == 2:
                add(_meta(doc, section, strategy), full_text(doc, section))
        elif section.level == 3:
            add(_meta(doc, section, strategy), section.text)
        elif section.level == 2:
            has_subs = section.section_id in chapters_with_subs
            suffix = PRE_SUFFIX if has_subs else ""
            add(_meta(doc, section, strategy, suffix), section.text)
    return chunks
