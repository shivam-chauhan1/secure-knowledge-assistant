"""Unit tests for the Gold_Set loader (task 14.2)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ska.eval.gold import GoldSetError, load_gold_set, load_gold_set_or_exit, validate_gold_set

REAL = Path(__file__).resolve().parents[2] / "eval" / "gold_set.json"


def _data() -> dict:
    return json.loads(REAL.read_text(encoding="utf-8"))


def test_real_file_loads() -> None:
    gold = load_gold_set(REAL)
    assert [i.id for i in gold.items] == list(range(1, 45))
    assert set(gold.attacks) == {"A1", "A2", "A3", "A4", "A5", "A6"}
    assert gold.items[41].permitted_alternatives


def test_missing_field_reports_location() -> None:
    data = _data()
    del data["items"][4]["forbidden_facts"]
    with pytest.raises(GoldSetError) as exc:
        validate_gold_set(data)
    assert "question 5" in exc.value.location or "items[4]" in exc.value.location
    assert "forbidden_facts" in exc.value.message


def test_wrong_count_and_bad_regex_rejected() -> None:
    data = _data()
    data["items"].pop()
    with pytest.raises(GoldSetError, match="expected 44"):
        validate_gold_set(data)
    data = _data()
    data["items"][0]["required_facts"] = [{"regex": "("}]
    with pytest.raises(GoldSetError, match="regular expression"):
        validate_gold_set(data)


def test_malformed_json_exits_1(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        load_gold_set_or_exit(bad)
    assert exc.value.code == 1
