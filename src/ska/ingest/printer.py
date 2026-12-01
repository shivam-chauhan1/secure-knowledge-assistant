"""Document_Printer: a Document to its canonical Markdown form.

The canonical form is the fixed point of ``parse(print(doc)) == doc``.
"""
from __future__ import annotations

import json

from ska.model import Document

_EXTRA_ESCAPES = {"\x85": "\\x85", "\u2028": "\\u2028", "\u2029": "\\u2029"}


def _quote(value: str) -> str:
    """Render ``value`` as a double-quoted YAML scalar.

    Quoting every scalar keeps values such as ``2.0``, ``2024-01-01`` or text
    containing colons as strings under the string-preserving BaseLoader.
    """
    out = json.dumps(value, ensure_ascii=False)
    for ch, esc in _EXTRA_ESCAPES.items():
        out = out.replace(ch, esc)
    return out


def print(doc: Document) -> str:  # noqa: A001 - name fixed by the design
    """Format ``doc`` as Front_Matter, the ``#`` title line, preamble and Sections."""
    required = [
        ("title", doc.title),
        ("doc_id", doc.doc_id),
        ("team", doc.team_tag),
        ("date", doc.date.isoformat()),
        ("version", doc.version_str),
    ]
    lines = ["---"]
    for key, value in required:
        lines.append(f"{key}: {_quote(value)}")
    for key in sorted(doc.optional_meta):
        lines.append(f"{_quote(key)}: {_quote(doc.optional_meta[key])}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {doc.title}")

    if doc.preamble is not None and doc.preamble.text:
        lines.append("")
        lines.append(doc.preamble.text)
    for section in doc.sections:
        lines.append("")
        lines.append(f"{'#' * section.level} {section.heading}")
        if section.text:
            lines.append("")
            lines.append(section.text)
    return "\n".join(lines) + "\n"
