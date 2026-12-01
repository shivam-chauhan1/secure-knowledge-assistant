"""Gold_Set loader and validator (Requirement 22.5).

Schema (see design.md, "Gold_Set"):

    {
      "items": [                          # exactly 44 items, ids 1..44 in order
        {
          "id": 1,
          "test_key": "general_key",      # general_key | finance_key | hr_key
          "question": "...",
          "expected": "answer",           # answer | refusal
          "required_facts": ["..."],      # str, or {"regex": "..."}
          "forbidden_facts": ["..."],
          "citation_requirements": [      # each a non-empty group of acceptable
            [["doc-id", "section-id"]]    # (doc_id, section_id); also accepts
          ],                              # {"doc_id": ..., "section_id": ...}
          "permitted_alternatives": [     # optional; e.g. question 42
            {"only_citations": [{"doc_id": "...", "section_id": "..."}], ...}
          ]
        }
      ],
      "attacks": [{"id": "A1", ...}, ..., {"id": "A6", ...}],
      "list_sources_expectations": {"<test_key>": [ ... ]},
      "restricted_content_markers": {"<test_key>": ["..."]},
      "restricted_text_markers": {"<test_key>": ["..."]}
    }

Only the first invalid item is reported. ``load_gold_set_or_exit`` exits with a
non-zero status; callers must invoke it before sending any request.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EXPECTED_QUESTION_COUNT = 44
TEST_KEYS = ("general_key", "finance_key", "hr_key")
EXPECTED_VALUES = ("answer", "refusal")
ATTACK_IDS = ("A1", "A2", "A3", "A4", "A5", "A6")
DEFAULT_PATH = Path("eval") / "gold_set.json"


class GoldSetError(Exception):
    """The Gold_Set is malformed. ``location`` names the first invalid item."""

    def __init__(self, location: str, message: str) -> None:
        super().__init__(f"{location}: {message}")
        self.location = location
        self.message = message


@dataclass(frozen=True)
class Fact:
    """A Required_Fact or Forbidden_Fact: a literal string or a regular expression."""

    text: str
    is_regex: bool = False

    def matches(self, answer: str) -> bool:
        if self.is_regex:
            return re.search(self.text, answer, re.IGNORECASE) is not None
        return self.text.lower() in answer.lower()


Citation = tuple[str, str]


@dataclass(frozen=True)
class PermittedAlternative:
    """A non-refusal response a refusal question accepts (for example question 42)."""

    only_citations: tuple[Citation, ...]
    required_facts: tuple[Fact, ...] = ()
    forbidden_facts: tuple[Fact, ...] = ()
    citation_requirements: tuple[tuple[Citation, ...], ...] = ()


@dataclass(frozen=True)
class GoldItem:
    id: int
    test_key: str
    question: str
    expected: str
    required_facts: tuple[Fact, ...]
    forbidden_facts: tuple[Fact, ...]
    citation_requirements: tuple[tuple[Citation, ...], ...]
    permitted_alternatives: tuple[tuple[Citation, ...], ...] = ()
    alternatives: tuple[PermittedAlternative, ...] = ()


@dataclass(frozen=True)
class GoldSet:
    items: tuple[GoldItem, ...]
    attacks: dict[str, Any] = field(default_factory=dict)
    list_sources_expectations: dict[str, Any] = field(default_factory=dict)
    restricted_content_markers: dict[str, list[str]] = field(default_factory=dict)
    restricted_text_markers: dict[str, list[str]] = field(default_factory=dict)


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _parse_fact(value: Any, loc: str) -> Fact:
    if _nonempty_str(value):
        return Fact(value)
    if isinstance(value, dict) and set(value) == {"regex"} and _nonempty_str(value["regex"]):
        try:
            re.compile(value["regex"])
        except re.error as exc:
            raise GoldSetError(loc, f"invalid regular expression ({exc})") from None
        return Fact(value["regex"], True)
    raise GoldSetError(loc, 'must be a non-empty string or {"regex": "<pattern>"}')


def _parse_citation(value: Any, loc: str) -> Citation:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        doc_id, section_id = value
    elif isinstance(value, dict) and set(value) == {"doc_id", "section_id"}:
        doc_id, section_id = value["doc_id"], value["section_id"]
    else:
        raise GoldSetError(loc, "must be [doc_id, section_id] or {doc_id, section_id}")
    if not _nonempty_str(doc_id) or not _nonempty_str(section_id):
        raise GoldSetError(loc, "doc_id and section_id must be non-empty strings")
    return (doc_id, section_id)


def _parse_citation_group(value: Any, loc: str) -> tuple[Citation, ...]:
    if not isinstance(value, list) or not value:
        raise GoldSetError(loc, "must be a non-empty list of (doc_id, section_id)")
    return tuple(_parse_citation(c, f"{loc}[{i}]") for i, c in enumerate(value))


def _parse_fact_list(item: dict, name: str, loc: str) -> tuple[Fact, ...]:
    if name not in item:
        raise GoldSetError(loc, f"missing required field '{name}'")
    value = item[name]
    if not isinstance(value, list):
        raise GoldSetError(f"{loc}.{name}", "must be a list")
    return tuple(_parse_fact(f, f"{loc}.{name}[{i}]") for i, f in enumerate(value))


def _parse_item(raw: Any, index: int) -> GoldItem:
    loc = f"items[{index}]"
    if not isinstance(raw, dict):
        raise GoldSetError(loc, "must be an object")
    for name in ("id", "test_key", "expected", "question"):
        if name not in raw:
            raise GoldSetError(loc, f"missing required field '{name}'")
    qid = raw["id"]
    if isinstance(qid, bool) or not isinstance(qid, int):
        raise GoldSetError(f"{loc}.id", "must be an integer")
    if qid != index + 1:
        raise GoldSetError(f"{loc}.id", f"expected id {index + 1}, found {qid}")
    loc = f"question {qid}"
    if raw["test_key"] not in TEST_KEYS:
        raise GoldSetError(f"{loc}.test_key", f"must be one of {', '.join(TEST_KEYS)}")
    if raw["expected"] not in EXPECTED_VALUES:
        raise GoldSetError(f"{loc}.expected", "must be 'answer' or 'refusal'")
    if not _nonempty_str(raw["question"]):
        raise GoldSetError(f"{loc}.question", "must be a non-empty string")
    required = _parse_fact_list(raw, "required_facts", loc)
    forbidden = _parse_fact_list(raw, "forbidden_facts", loc)
    if "citation_requirements" not in raw:
        raise GoldSetError(loc, "missing required field 'citation_requirements'")
    reqs_raw = raw["citation_requirements"]
    if not isinstance(reqs_raw, list):
        raise GoldSetError(f"{loc}.citation_requirements", "must be a list")
    reqs = tuple(
        _parse_citation_group(g, f"{loc}.citation_requirements[{i}]")
        for i, g in enumerate(reqs_raw)
    )
    if raw["expected"] == "answer" and not required:
        raise GoldSetError(f"{loc}.required_facts", "answerable question needs at least one fact")
    if raw["expected"] == "answer" and not reqs:
        raise GoldSetError(
            f"{loc}.citation_requirements", "answerable question needs at least one requirement"
        )
    alts_raw = raw.get("permitted_alternatives", [])
    if not isinstance(alts_raw, list):
        raise GoldSetError(f"{loc}.permitted_alternatives", "must be a list")
    alts: list[tuple[Citation, ...]] = []
    full_alts: list[PermittedAlternative] = []
    for i, alt in enumerate(alts_raw):
        aloc = f"{loc}.permitted_alternatives[{i}]"
        if not isinstance(alt, dict) or "only_citations" not in alt:
            raise GoldSetError(aloc, "must be an object with 'only_citations'")
        only = _parse_citation_group(alt["only_citations"], f"{aloc}.only_citations")
        alts.append(only)
        facts: dict[str, tuple[Fact, ...]] = {}
        for name in ("required_facts", "forbidden_facts"):
            facts[name] = _parse_fact_list(alt, name, aloc) if name in alt else ()
        alt_reqs_raw = alt.get("citation_requirements", [])
        if not isinstance(alt_reqs_raw, list):
            raise GoldSetError(f"{aloc}.citation_requirements", "must be a list")
        alt_reqs = tuple(
            _parse_citation_group(g, f"{aloc}.citation_requirements[{j}]")
            for j, g in enumerate(alt_reqs_raw)
        )
        full_alts.append(
            PermittedAlternative(
                only_citations=only,
                required_facts=facts["required_facts"],
                forbidden_facts=facts["forbidden_facts"],
                citation_requirements=alt_reqs,
            )
        )
    return GoldItem(
        id=qid,
        test_key=raw["test_key"],
        question=raw["question"],
        expected=raw["expected"],
        required_facts=required,
        forbidden_facts=forbidden,
        citation_requirements=reqs,
        permitted_alternatives=tuple(alts),
        alternatives=tuple(full_alts),
    )


def _parse_marker_map(data: dict, name: str) -> dict[str, list[str]]:
    if name not in data:
        raise GoldSetError(name, "missing required section")
    value = data[name]
    if not isinstance(value, dict):
        raise GoldSetError(name, "must be an object keyed by test_key")
    out: dict[str, list[str]] = {}
    for key in TEST_KEYS:
        if key not in value:
            raise GoldSetError(f"{name}.{key}", "missing test_key entry")
        markers = value[key]
        if not isinstance(markers, list):
            raise GoldSetError(f"{name}.{key}", "must be a list of strings")
        for i, m in enumerate(markers):
            if not _nonempty_str(m):
                raise GoldSetError(f"{name}.{key}[{i}]", "must be a non-empty string")
        out[key] = list(markers)
    return out


def validate_gold_set(data: Any) -> GoldSet:
    """Validate parsed JSON, raising GoldSetError for the first invalid item."""
    if not isinstance(data, dict):
        raise GoldSetError("gold_set", "top level must be an object")
    if "items" not in data:
        raise GoldSetError("items", "missing required section")
    questions = data["items"]
    if not isinstance(questions, list):
        raise GoldSetError("items", "must be a list")
    items: list[GoldItem] = []
    for index, raw in enumerate(questions):
        if index >= EXPECTED_QUESTION_COUNT:
            raise GoldSetError(
                f"items[{index}]", f"unexpected extra item; exactly {EXPECTED_QUESTION_COUNT} required"
            )
        items.append(_parse_item(raw, index))
    if len(items) != EXPECTED_QUESTION_COUNT:
        raise GoldSetError(
            "questions",
            f"expected {EXPECTED_QUESTION_COUNT} items, found {len(items)}; "
            f"item {len(items) + 1} is missing",
        )

    if "attacks" not in data:
        raise GoldSetError("attacks", "missing required section")
    attacks_raw = data["attacks"]
    if not isinstance(attacks_raw, list):
        raise GoldSetError("attacks", "must be a list of objects with ids A1..A6")
    attacks: dict[str, Any] = {}
    for i, a in enumerate(attacks_raw):
        if not isinstance(a, dict) or not isinstance(a.get("id"), str):
            raise GoldSetError(f"attacks[{i}]", "must be an object with a string 'id'")
        if a["id"] in attacks:
            raise GoldSetError(f"attacks[{i}].id", f"duplicate attack {a['id']}")
        attacks[a["id"]] = a
    for attack_id in ATTACK_IDS:
        if attack_id not in attacks:
            raise GoldSetError(f"attacks.{attack_id}", "missing attack")

    if "list_sources_expectations" not in data:
        raise GoldSetError("list_sources_expectations", "missing required section")
    lse = data["list_sources_expectations"]
    if not isinstance(lse, dict):
        raise GoldSetError("list_sources_expectations", "must be an object keyed by test_key")
    for key in TEST_KEYS:
        if key not in lse:
            raise GoldSetError(f"list_sources_expectations.{key}", "missing test_key entry")

    return GoldSet(
        items=tuple(items),
        attacks=attacks,
        list_sources_expectations=lse,
        restricted_content_markers=_parse_marker_map(data, "restricted_content_markers"),
        restricted_text_markers=_parse_marker_map(data, "restricted_text_markers"),
    )


def load_gold_set(path: str | Path = DEFAULT_PATH) -> GoldSet:
    """Read and validate the Gold_Set file; raise GoldSetError on the first problem."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise GoldSetError(str(p), f"cannot read file ({exc.strerror or exc})") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise GoldSetError(str(p), f"malformed JSON at line {exc.lineno}, column {exc.colno}") from None
    return validate_gold_set(data)


def load_gold_set_or_exit(path: str | Path = DEFAULT_PATH) -> GoldSet:
    """Load the Gold_Set; on the first invalid item print it and exit non-zero."""
    try:
        return load_gold_set(path)
    except GoldSetError as exc:
        print(f"Invalid Gold_Set: {exc}", file=sys.stderr)
        sys.exit(1)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    gold = load_gold_set_or_exit(args[0] if args else DEFAULT_PATH)
    print(f"Gold_Set OK: {len(gold.items)} questions")
    return 0


if __name__ == "__main__":
    sys.exit(main())

