"""Text normalisation and Front_Matter parsing/validation for one Markdown file."""
from __future__ import annotations

import datetime
import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

import yaml

from ska.model import IngestionError

REQUIRED_FIELDS: tuple[str, ...] = ("title", "doc_id", "team", "date", "version")

_DOC_ID_RE = re.compile(r"[a-z0-9-]+")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_VERSION_RE = re.compile(r"[0-9]+(?:\.[0-9]+)*")


@dataclass(frozen=True)
class FrontMatter:
    title: str
    doc_id: str
    team_tag: str
    date: datetime.date
    version: tuple[int, ...]
    version_str: str
    optional_meta: dict[str, str] = field(default_factory=dict, hash=False, compare=True)


@dataclass(frozen=True)
class FrontMatterResult:
    """Outcome of parsing: either ``front_matter`` and ``body`` or ``errors``."""

    front_matter: FrontMatter | None
    body: str
    errors: tuple[IngestionError, ...] = ()

    @property
    def ok(self) -> bool:
        return self.front_matter is not None and not self.errors


def normalise_text(raw: bytes) -> str:
    """Decode UTF-8, strip a leading BOM, and convert CRLF and CR to LF.

    Raises UnicodeDecodeError when ``raw`` is not valid UTF-8.
    """
    text = raw.decode("utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split_front_matter(text: str) -> tuple[str, str] | None:
    """Split normalised text into (yaml_block, body); None if no delimited block."""
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1 :])
    return None


def _scalar_to_str(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _validate(
    mapping: dict[str, Any], filename: str, team_tags: Iterable[str]
) -> tuple[FrontMatter | None, list[IngestionError]]:
    errors: list[IngestionError] = []

    def err(msg: str) -> None:
        errors.append(IngestionError(filename, msg))

    values: dict[str, str] = {}
    for name in REQUIRED_FIELDS:
        raw = mapping.get(name)
        if raw is None or not isinstance(raw, str) or raw.strip() == "":
            err(f"missing required front matter field '{name}'")
        else:
            values[name] = raw.strip()

    doc_id = values.get("doc_id")
    if doc_id is not None and not _DOC_ID_RE.fullmatch(doc_id):
        err(f"invalid doc_id '{doc_id}': must match ^[a-z0-9-]+$")

    parsed_date: datetime.date | None = None
    date_s = values.get("date")
    if date_s is not None:
        try:
            if not _DATE_RE.fullmatch(date_s):
                raise ValueError
            parsed_date = datetime.date(int(date_s[:4]), int(date_s[5:7]), int(date_s[8:10]))
        except ValueError:
            err(f"invalid date '{date_s}': must be a real calendar date in YYYY-MM-DD format")

    version: tuple[int, ...] | None = None
    version_s = values.get("version")
    if version_s is not None:
        if _VERSION_RE.fullmatch(version_s):
            version = tuple(int(p) for p in version_s.split("."))
        else:
            err(f"invalid version '{version_s}': must be dot-separated non-negative integers")

    team = values.get("team")
    if team is not None:
        allowed = sorted(set(team_tags))
        if team not in allowed:
            err(f"invalid team '{team}': must be one of {', '.join(allowed)}")

    if errors:
        return None, errors

    optional = {
        k: _scalar_to_str(v)
        for k, v in mapping.items()
        if isinstance(k, str) and k not in REQUIRED_FIELDS
    }
    assert parsed_date is not None and version is not None and doc_id is not None
    assert team is not None
    return (
        FrontMatter(
            title=values["title"],
            doc_id=doc_id,
            team_tag=team,
            date=parsed_date,
            version=version,
            version_str=version_s or "",
            optional_meta=optional,
        ),
        [],
    )


def parse_front_matter(
    raw: bytes, filename: str, team_tags: Iterable[str]
) -> FrontMatterResult:
    """Normalise ``raw``, parse and validate its Front_Matter.

    ``team_tags`` are the Team_Tags of the Access_Policy. Errors name ``filename``
    and each missing field or bad value; on any error no FrontMatter is returned.
    """
    try:
        text = normalise_text(raw)
    except UnicodeDecodeError:
        return FrontMatterResult(None, "", (IngestionError(filename, "file is not valid UTF-8"),))

    parts = split_front_matter(text)
    if parts is None:
        return FrontMatterResult(
            None,
            text,
            (IngestionError(filename, "missing or unterminated front matter block"),),
        )
    yaml_block, body = parts

    try:
        loaded = yaml.load(yaml_block, Loader=yaml.BaseLoader)  # noqa: S506 - BaseLoader is string-only
    except yaml.YAMLError:
        return FrontMatterResult(
            None, body, (IngestionError(filename, "front matter is not valid YAML"),)
        )
    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        return FrontMatterResult(
            None, body, (IngestionError(filename, "front matter must be a YAML mapping"),)
        )

    fm, errors = _validate(loaded, filename, team_tags)
    return FrontMatterResult(fm, body, tuple(errors))
