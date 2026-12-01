from ska.ingest.parser import parse
from ska.ingest.sections import full_text, slugify

TEAMS = ["hr", "finance", "all"]

FM = "---\ntitle: T\ndoc_id: t-doc\nteam: hr\ndate: 2024-01-02\nversion: 1.0\n---\n"


def _doc(body: str, eol: str = "\n"):
    return parse((FM + body).replace("\n", eol).encode(), "t.md", TEAMS)


def test_slugify_examples():
    assert slugify("Band Structure") == "band-structure"
    assert slugify("5.3 Working from Another Location") == "5-3-working-from-another-location"


def test_split_preamble_chapters_subsections_and_numbers():
    doc = _doc(
        "# Title Here\n\nIntro.\n\n## 5.3 Work\n\nBody\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "### Rules\n\nsub text\n\n#### Deep\n\nmore\n\n## Rules\n\nx\n"
    )
    assert doc.preamble.section_id == "preamble"
    assert doc.preamble.heading == "Title Here"
    ids = [s.section_id for s in doc.sections]
    assert ids == ["5-3-work", "rules", "rules-2"]
    ch, sub, ch2 = doc.sections
    assert ch.section_number == "5.3" and ch.level == 2
    assert "| 1 | 2 |" in ch.text and "sub text" not in ch.text
    assert sub.parent_chapter_id == "5-3-work" and sub.parent_chapter_heading == "5.3 Work"
    assert "#### Deep" in sub.text
    assert ch2.parent_chapter_id is None
    assert "sub text" in full_text(doc, ch)


def test_fenced_hash_lines_are_body_text():
    doc = _doc("# T\n\n## A\n\n```\n## not heading\n```\n\n~~~\n# x\n~~~\n\n## B\n")
    assert [s.section_id for s in doc.sections] == ["a", "b"]
    assert "## not heading" in doc.sections[0].text and "# x" in doc.sections[0].text


def test_crlf_equals_lf_and_errors_returned():
    assert _doc("# T\n\n## A\n\nx\n") == _doc("# T\n\n## A\n\nx\n", "\r\n")
    errs = parse(b"no front matter", "bad.md", TEAMS)
    assert isinstance(errs, list) and errs[0].filename == "bad.md"
