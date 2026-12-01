"""Document_Parser: one Markdown file to a Document or a list of IngestionErrors."""
from __future__ import annotations

from typing import Iterable

from ska.ingest.frontmatter import parse_front_matter
from ska.ingest.sections import split_sections
from ska.model import Document, IngestionError

ParseResult = Document | list[IngestionError]


def parse(raw: bytes, filename: str, team_tags: Iterable[str]) -> ParseResult:
    """Parse ``raw`` into a Document, or return the errors that reject the file.

    ``team_tags`` are the Team_Tags of the Access_Policy. Files that differ only
    in line endings or a leading BOM produce equal Documents.
    """
    result = parse_front_matter(raw, filename, team_tags)
    fm = result.front_matter
    if fm is None or result.errors:
        return list(result.errors)
    preamble, sections = split_sections(result.body, fm.title)
    return Document(
        doc_id=fm.doc_id,
        title=fm.title,
        team_tag=fm.team_tag,
        date=fm.date,
        version=fm.version,
        version_str=fm.version_str,
        optional_meta=dict(fm.optional_meta),
        preamble=preamble,
        sections=sections,
    )
