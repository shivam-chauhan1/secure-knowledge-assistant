from pathlib import Path

from ska.eval.calibrate import (
    apply_default,
    calibrate,
    containment_from_sections,
    recommend_threshold,
)
from ska.eval.gold import load_gold_set

GOLD = load_gold_set(Path("eval") / "gold_set.json")


def test_recommend_is_below_lowest():
    assert recommend_threshold(None) is None
    for low in (-7.3, 0.0, 4.26):
        assert recommend_threshold(low) < low


def test_calibrate_with_stub_search():
    expected = {}
    for item in GOLD.items:
        if item.expected == "answer":
            expected[item.question] = item.citation_requirements

    def search(query, team):
        if query in expected:
            # every requirement's first section, descending scores
            out = []
            score = 3.0
            for group in expected[query]:
                doc, sec = group[0]
                out.append({"doc_id": doc, "section_id": sec, "rerank_score": score})
                score -= 1.0
            return out
        return [{"doc_id": "x", "section_id": "y", "rerank_score": -5.0}]

    report = calibrate(GOLD, search)
    assert len(report["answerable"]) == 35
    assert len(report["refusals"]) == 9
    assert report["highest_refusal_top_score"] is not None
    assert report["expected_sections_not_in_top_5"] == 0
    assert report["recommended_threshold"] < report["lowest_expected_score"]


def test_missing_expected_section_is_counted():
    report = calibrate(GOLD, lambda q, t: [])
    assert report["expected_sections_not_in_top_5"] > 0
    assert report["recommended_threshold"] is None


def test_containment_and_apply_default(tmp_path):
    class R:
        def __init__(self, d, s, p):
            self.doc_id, self.section_id, self.parent_chapter_id = d, s, p

    assert containment_from_sections([R("d", "c1", None), R("d", "s1", "c1")]) == {("d", "c1"): [("d", "s1")]}

    cfg = tmp_path / "config.py"
    cfg.write_text("# Permissive on purpose: x\nDEFAULT_RELEVANCE_THRESHOLD = -100.0\n")
    env = tmp_path / ".env.example"
    env.write_text("TOP_K=5\nRELEVANCE_THRESHOLD=-100.0\n")
    apply_default(-6.5, cfg, env)
    assert "DEFAULT_RELEVANCE_THRESHOLD = -6.5" in cfg.read_text()
    assert "RELEVANCE_THRESHOLD=-6.5" in env.read_text()
