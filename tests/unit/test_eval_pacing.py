"""Pacing, 503 retry and partial-report naming of the Evaluation_Harness (no network)."""
import json
import os
import time
from types import SimpleNamespace

from ska.constants import UNAVAILABLE_BODY_BYTES
from ska.docs.readme_sections import find_latest_report
from ska.eval import runner
from ska.eval.attacks import AttackRunOutcome, CallLedger
from ska.eval.clients import AskResponse
from ska.eval.report import EvaluationData, write_report
from ska.eval.runner import TrackedAsk
from ska.eval.scoring import LatencyRecorder

OK = b'{"answer":"x"}'


class StubAsk:
    def __init__(self, statuses, events=None):
        self.statuses = list(statuses)
        self.events = events if events is not None else []
        self.n = 0

    def ask(self, question, api_key=None):
        self.n += 1
        self.events.append("ask")
        status = self.statuses.pop(0)
        body = UNAVAILABLE_BODY_BYTES if status == 503 else OK
        return AskResponse(status, body, f"rid-{self.n}", 12.5)


def _tracked(stub, events, **kw):
    ledger, lat = CallLedger(), LatencyRecorder()
    stub.events = events
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        events.append(("sleep", s))

    return TrackedAsk(stub, lat, ledger, "measure", sleep=sleep, **kw), ledger, lat, sleeps


def test_delay_before_each_ask_and_not_in_latency():
    events = []
    t, ledger, lat, sleeps = _tracked(StubAsk([200, 200], events), events, delay_s=8)
    t.ask("q1", "k")
    t.ask("q2", "k")
    assert events == [("sleep", 8), "ask", ("sleep", 8), "ask"]
    # recorded latency is the client's own timed value, without the sleep
    assert lat.samples["ask"] == [12.5, 12.5]
    assert len(ledger.entries) == 2


def test_no_delay_by_default():
    events = []
    t, *_ = _tracked(StubAsk([200]), events)
    t.ask("q", "k")
    assert events == ["ask"]


def test_retry_503_records_every_try_and_only_final_latency():
    events = []
    t, ledger, lat, sleeps = _tracked(StubAsk([503, 503, 200], events), events, retries=3)
    r = t.ask("q", "k")
    assert r.status == 200
    assert sleeps == [20.0, 20.0]
    assert [e.status for e in ledger.entries] == [503, 503, 200]
    assert [e.request_id for e in ledger.entries] == ["rid-1", "rid-2", "rid-3"]
    assert lat.samples["ask"] == [12.5]


def test_retries_exhausted_returns_last_503():
    events = []
    t, ledger, _, sleeps = _tracked(StubAsk([503, 503, 503]), events, retries=2)
    assert t.ask("q", "k").status == 503
    assert len(ledger.entries) == 3 and len(sleeps) == 2


def test_no_retry_by_default_or_for_other_errors():
    events = []
    t, ledger, _, sleeps = _tracked(StubAsk([503]), events)
    assert t.ask("q", "k").status == 503 and sleeps == [] and len(ledger.entries) == 1


def test_attacks_are_paced_but_never_retried(monkeypatch, tmp_path):
    seen = {}
    stub = StubAsk([503, 503, 503])
    sleeps = []

    def fake_answers(gold, ask, keys, version, log):
        seen["measure"] = ask.ask("q", "k")  # 503 then 200 would be retried; stub gives 503, 503
        return [], [], True, []

    def fake_attacks(ctx):
        seen["attack"] = ctx.ask_client.ask("attack", "k")
        seen["ledger"] = len(ctx.ledger.entries)
        return AttackRunOutcome([], [])

    monkeypatch.setattr(runner, "measure_retrieval", lambda *a, **k: [])
    monkeypatch.setattr(runner, "measure_answers", fake_answers)
    monkeypatch.setattr(runner, "run_attacks_and_checks", fake_attacks)
    monkeypatch.setattr(runner, "AttackContext", lambda **kw: SimpleNamespace(**kw))
    gold = SimpleNamespace(items=[])
    runner.run_evaluation(
        gold, stub, object(), {"general_key": "g"}, output_dir=tmp_path,
        ask_delay_s=3, ask_retries=1, ask_retry_wait_s=20, sleep=sleeps.append,
    )
    # measurement: delay, try, wait, delay, try (2 calls, both 503, both in the ledger)
    assert seen["measure"].status == 503
    assert sleeps[:3] == [3, 20, 3]
    # attack: one paced call, no retry (stub would have had nothing left to serve anyway)
    assert seen["attack"].status == 503
    assert sleeps[3] == 3 and len(sleeps) == 4
    assert stub.n == 3
    assert seen["ledger"] == 2  # the measurement tries; attack calls are recorded by the context


def test_partial_report_does_not_overwrite_complete(tmp_path):
    data = EvaluationData(config={"timestamp": "t"})
    md, js = write_report(data, tmp_path)
    assert js.name == "evaluation_report.json"
    complete = js.read_text(encoding="utf-8")
    pmd, pjs = write_report(data, tmp_path, partial=True, stop_reason="A3 failed")
    assert pjs.name == "evaluation_report.partial.json"
    assert pmd.name == "evaluation_report.partial.md"
    assert js.read_text(encoding="utf-8") == complete
    assert json.loads(pjs.read_text(encoding="utf-8"))["report_type"] == "partial"
    # a later complete run removes the stale partial files
    write_report(data, tmp_path)
    assert not pjs.exists() and not pmd.exists()


def test_find_latest_report_ignores_partial_when_complete_exists(tmp_path):
    complete = tmp_path / "evaluation_report.json"
    partial = tmp_path / "evaluation_report.partial.json"
    complete.write_text("{}", encoding="utf-8")
    partial.write_text("{}", encoding="utf-8")
    now = time.time()
    os.utime(complete, (now - 100, now - 100))
    os.utime(partial, (now, now))  # newer, still ignored
    assert find_latest_report(tmp_path) == complete
    complete.unlink()
    assert find_latest_report(tmp_path) == partial
