"""Split a normalised Markdown body into a preamble, Chapters and Subsections."""
from __future__ import annotations

import re
from dataclasses import dataclass

from ska.model import Document, Section

PREAMBLE_ID = "preamble"
FALLBACK_ID = "section"

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_CLOSING_HASHES_RE = re.compile(r"(?:^|[ \t]+)#+$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_NUMBER_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)*)\.?(?=\s|$)")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def slugify(heading: str) -> str:
    """Lowercase, one hyphen per run of non-alphanumerics, trimmed of hyphens."""
    return _NON_ALNUM_RE.sub("-", heading.lower()).strip("-")


def section_number(heading: str) -> str | None:
    """Leading number such as ``5.3`` of ``5.3 Working from Another Location``."""
    m = _NUMBER_RE.match(heading)
    return m.group(1) if m else None


class _IdAllocator:
    """Allocates Section_IDs, adding ``-2``, ``-3``, ... for collisions."""

    def __init__(self) -> None:
        self._used: set[str] = set()
        self._counts: dict[str, int] = {}

    def reserve(self, section_id: str) -> None:
        self._used.add(section_id)
        self._counts.setdefault(section_id, 1)

    def allocate(self, heading: str) -> str:
        base = slugify(heading) or FALLBACK_ID
        n = self._counts.get(base, 0)
        while True:
            n += 1
            candidate = base if n == 1 else f"{base}-{n}"
            if candidate not in self._used:
                break
        self._counts[base] = n
        self._used.add(candidate)
        return candidate


@dataclass
class _Block:
    level: int  # 2 or 3
    heading: str
    lines: list[str]


def _clean(lines: list[str]) -> str:
    """Join lines, dropping blank lines at the edges only."""
    start, end = 0, len(lines)
    while start < end and lines[start].strip() == "":
        start += 1
    while end > start and lines[end - 1].strip() == "":
        end -= 1
    return "\n".join(lines[start:end])


def _heading(line: str) -> tuple[int, str] | None:
    m = _HEADING_RE.match(line)
    if m is None:
        return None
    text = _CLOSING_HASHES_RE.sub("", (m.group(2) or "").strip()).strip()
    return len(m.group(1)), text


def split_sections(
    body: str, doc_title: str
) -> tuple[Section | None, tuple[Section, ...]]:
    """Return ``(preamble, sections)`` for a normalised body.

    ``sections`` lists Chapters and Subsections in document order. Each Section's
    ``text`` is its own text only: a Chapter's text stops at its first Subsection.
    Use :func:`full_text` for a Chapter including its Subsections.
    """
    preamble_lines: list[str] = []
    title_heading: str | None = None
    blocks: list[_Block] = []
    current: list[str] = preamble_lines

    fence_char = ""
    fence_len = 0
    for line in body.split("\n"):
        if fence_char:
            current.append(line)
            stripped = line.strip()
            if (
                len(stripped) >= fence_len
                and stripped == fence_char * len(stripped)
            ):
                fence_char, fence_len = "", 0
            continue
        fm = _FENCE_OPEN_RE.match(line)
        if fm is not None and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            fence_char, fence_len = fm.group(1)[0], len(fm.group(1))
            current.append(line)
            continue
        h = _heading(line)
        if h is not None:
            level, text = h
            if level == 1 and title_heading is None and not blocks:
                title_heading = text
                continue
            if level == 2 or (level == 3 and blocks):
                block = _Block(level, text, [])
                blocks.append(block)
                current = block.lines
                continue
        current.append(line)

    ids = _IdAllocator()
    preamble_text = _clean(preamble_lines)
    preamble: Section | None = None
    if preamble_text:
        ids.reserve(PREAMBLE_ID)
        preamble = Section(
            section_id=PREAMBLE_ID,
            level=1,
            heading=title_heading if title_heading is not None else doc_title,
            section_number=None,
            parent_chapter_id=None,
            parent_chapter_heading=None,
            text=preamble_text,
        )

    sections: list[Section] = []
    chapter_id: str | None = None
    chapter_heading: str | None = None
    for block in blocks:
        sid = ids.allocate(block.heading)
        if block.level == 2:
            chapter_id, chapter_heading = sid, block.heading
            parent_id = parent_heading = None
        else:
            parent_id, parent_heading = chapter_id, chapter_heading
        sections.append(
            Section(
                section_id=sid,
                level=block.level,
                heading=block.heading,
                section_number=section_number(block.heading),
                parent_chapter_id=parent_id,
                parent_chapter_heading=parent_heading,
                text=_clean(block.lines),
            )
        )
    return preamble, tuple(sections)


def full_text(doc: Document, section: Section) -> str:
    """Section text for ``get_document_section``.

    A Chapter is returned with its Subsections (their headings restored at ``###``);
    any other Section returns its own text.
    """
    if section.level != 2:
        return section.text
    parts = [section.text] if section.text else []
    for sub in doc.sections:
        if sub.level == 3 and sub.parent_chapter_id == section.section_id:
            parts.append(f"### {sub.heading}")
            if sub.text:
                parts.append(sub.text)
    return "\n\n".join(parts)
