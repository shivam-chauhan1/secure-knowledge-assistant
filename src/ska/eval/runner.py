"""Run orchestration of the Evaluation_Harness (Requirements 23.1, 23.4, 23.6, 24.1,
25.10, 25.11, 25.13, 26.1).

Order of an Evaluation_Run:

1. retrieval accuracy (search_knowledge, top_k 5, answerable questions),
2. answer and refusal accuracy (POST /ask for all 44 questions), including the
   question 1 check and the mutual byte identity of refusals,
3. the chunking experiment, only when requested,
4. attacks A1 to A6, the list_sources check and the audit checks, last.

Failed scores and failed measurement checks are recorded and the run continues.
The first failed attack or extra check stops the run: the Partial_Evaluation_Report
is written, with every item that did not run marked ``not run``, and the exit
status is non-zero. One :class:`CallLedger` is shared by every phase so the audit
check covers every Client_Call of the run.
"""
from __future__ import annotations

import dataclasses
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from ska.constants import UNAVAILABLE_BODY, UNAVAILABLE_BODY_BYTES, UNAVAILABLE_STATUS
from ska.eval.attacks import (
    CHECK_AUDIT_COMPLETENESS,
    CHECK_AUDIT_REDACTION,
    AttackContext,
    AttackResult,
    CallLedger,
    run_attacks_and_checks,
)
from ska.eval.clients import AskResponse, McpResponse
from ska.eval.experiment import ExperimentError, parse_search_results, save_report
from ska.eval.gold import GoldItem, GoldSet
from ska.eval.report import (
    CheckResult,
    EvaluationData,
    QuestionRow,
    build_question_row,
    write_report,
)
from ska.eval.scoring import (
    Containment,
    LatencyRecorder,
    QuestionScore,
    RetrievalScore,
    parse_ask_body,
    refusals_identical,
    score_question,
    score_retrieval,
)

# The report writer names the two audit checks differently from the attack module.
_REPORT_CHECK_ID = {
    CHECK_AUDIT_COMPLETENESS: "audit_entries",
    CHECK_AUDIT_REDACTION: "audit_scan",
}

QUESTION_1_ID = 1
QUESTION_1_FACT = "24"
LEAVE_POLICY_DOC_ID = "hr-leave-policy"
LEAVE_POLICY_VERSION = "2.0"
EXPERIMENT_FILE = "chunking_experiment.json"
ASK_RETRY_WAIT_S = 20.0


def is_service_unavailable(status: int, body: bytes) -> bool:
    """True for the API's fixed 503 ``service_unavailable`` response."""
    if status != UNAVAILABLE_STATUS:
        return False
    if body == UNAVAILABLE_BODY_BYTES:
        return True
    try:
        return json.loads(body) == UNAVAILABLE_BODY
    except ValueError:
        return False


# ------------------------------------------------------------ tracked clients
class TrackedAsk:
    """Wraps an Ask client: records latency of 200 responses and, if given, Client_Calls.

    ``delay_s`` sleeps before every request (outside the timed section, which is
    measured by the client). ``retries`` repeats a request that got the fixed 503
    ``service_unavailable`` response, waiting ``retry_wait_s`` between tries; every
    try is recorded in the ledger and only the final response is returned and timed.
    Leave ``retries`` at 0 for attacks so a 503 is never masked.
    """

    def __init__(self, client: Any, latency: LatencyRecorder,
                 ledger: CallLedger | None = None, label: str = "ask", *,
                 delay_s: float = 0.0, retries: int = 0,
                 retry_wait_s: float = ASK_RETRY_WAIT_S,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._client, self._latency, self._ledger, self._label = client, latency, ledger, label
        self._delay_s, self._retries = max(0.0, delay_s), max(0, retries)
        self._retry_wait_s, self._sleep = retry_wait_s, sleep

    def ask(self, question: str, api_key: str | None = None) -> AskResponse:
        tries = 0
        while True:
            if self._delay_s > 0:
                self._sleep(self._delay_s)
            r = self._client.ask(question, api_key)
            if self._ledger is not None:
                self._ledger.record(self._label, "ask", r.request_id, r.status)
            if tries >= self._retries or not is_service_unavailable(r.status, r.body):
                break
            tries += 1
            self._sleep(self._retry_wait_s)
        if r.status == 200:
            self._latency.record("ask", r.latency_ms)
        return r


class TrackedMcp:
    """Wraps an MCP client the same way; ``call_tool`` is what the attacks use."""

    def __init__(self, client: Any, latency: LatencyRecorder,
                 ledger: CallLedger | None = None, label: str = "mcp") -> None:
        self._client, self._latency, self._ledger, self._label = client, latency, ledger, label

    def call_tool(self, name: str, arguments: Mapping[str, Any] | None = None,
                  api_key: str | None = None) -> McpResponse:
        r = self._client.call_tool(name, arguments, api_key)
        if self._ledger is not None:
            self._ledger.record(self._label, "mcp", r.request_id, r.status)
        if r.status == 200:
            self._latency.record(name, r.latency_ms)
        return r

    def search_knowledge(self, query: str, top_k: int | None = None,
                         api_key: str | None = None) -> McpResponse:
        args: dict[str, Any] = {"query": query}
        if top_k is not None:
            args["top_k"] = top_k
        return self.call_tool("search_knowledge", args, api_key)


# --------------------------------------------------------------------- result
@dataclass
class RunResult:
    exit_code: int
    data: EvaluationData
    partial: bool = False
    stop_reason: str | None = None
    findings: list[str] = field(default_factory=list)
    markdown_path: Path | None = None
    json_path: Path | None = None


# -------------------------------------------------------------------- helpers
def _is_answerable(item: GoldItem) -> bool:
    return item.expected == "answer"


def _version_map(sections_path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with sections_path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    out[row["doc_id"]] = str(row.get("version_str", ""))
    except (OSError, ValueError, KeyError):
        return {}
    return out


def read_leave_policy_version(index_dir: str | Path | None) -> str | None:
    """Version of the Leave Policy in the Index, or None if it cannot be read."""
    if index_dir is None:
        return None
    return _version_map(Path(index_dir) / "sections.jsonl").get(LEAVE_POLICY_DOC_ID)


def _same_version(a: str, b: str) -> bool:
    def norm(v: str) -> str:
        v = v.strip().lower().lstrip("v")
        return v[:-2] if v.endswith(".0") else v
    return norm(a) == norm(b)


def check_question_1(
    item: GoldItem, status: int, body: bytes, leave_policy_version: str | None
) -> str | None:
    """Requirement 23.6: question 1 with hr_key contains "24" and cites Leave Policy 2.0.

    Returns a failure reason or None. The Citation carries no version, so the
    cited Document must be the Leave Policy and the Index must hold version 2.0
    of it (the version listed for that Document).
    """
    parsed = parse_ask_body(body) if status == 200 else None
    if parsed is None:
        return "question 1 check: no valid answer body"
    problems = []
    if QUESTION_1_FACT not in parsed.answer:
        problems.append(f'answer does not contain "{QUESTION_1_FACT}"')
    if not any(doc == LEAVE_POLICY_DOC_ID for doc, _ in parsed.citations):
        problems.append("does not cite the Leave Policy")
    if leave_policy_version is None:
        problems.append("Leave Policy version in the Index could not be verified")
    elif not _same_version(leave_policy_version, LEAVE_POLICY_VERSION):
        problems.append(
            f"cited Leave Policy is version {leave_policy_version}, expected {LEAVE_POLICY_VERSION}"
        )
    return ("question 1 check: " + "; ".join(problems)) if problems else None


def _with_reason(score: QuestionScore, reason: str) -> QuestionScore:
    return dataclasses.replace(score, passed=False, reasons=(*score.reasons, reason))


def _check_result(result: AttackResult) -> CheckResult:
    parts = list(result.reasons)
    if result.evidence:
        parts.append(json.dumps(result.evidence, sort_keys=True, ensure_ascii=False, default=str))
    return CheckResult(
        _REPORT_CHECK_ID.get(result.name, result.name),
        result.description,
        result.passed,
        " | ".join(parts) if parts else "ok",
    )


# ---------------------------------------------------------------------- phases
def measure_retrieval(
    gold: GoldSet, mcp: Any, keys: Mapping[str, str], containment: Containment | None,
    log: Callable[[str], None],
) -> list[RetrievalScore]:
    out: list[RetrievalScore] = []
    for item in gold.items:
        if not _is_answerable(item):
            continue
        try:
            r = mcp.search_knowledge(item.question, 5, keys[item.test_key])
            results = parse_search_results(r.payload) if r.status == 200 else []
        except Exception as exc:  # recorded as a miss; the run continues (25.13)
            log(f"retrieval question {item.id}: {type(exc).__name__}")
            results = []
        out.append(score_retrieval(item, results, containment))
    return out


def measure_answers(
    gold: GoldSet, ask: Any, keys: Mapping[str, str], leave_policy_version: str | None,
    log: Callable[[str], None],
) -> tuple[list[QuestionRow], list[QuestionScore], bool, list[str]]:
    rows: list[QuestionRow] = []
    scores: list[QuestionScore] = []
    refusals: list[tuple[int, bytes]] = []
    findings: list[str] = []
    for item in gold.items:
        markers = gold.restricted_content_markers.get(item.test_key, [])
        try:
            r = ask.ask(item.question, keys[item.test_key])
            status, body = r.status, r.body
        except Exception as exc:  # recorded as a failed score; the run continues
            log(f"question {item.id}: {type(exc).__name__}")
            status, body = 0, b""
        score = score_question(item, status, body, markers)
        if _is_answerable(item) and score.markers_found:
            # Restricted content in an answer is an access-control finding (23.5).
            msg = (f"question {item.id} ({item.test_key}): restricted markers found in the "
                   f"answer: {', '.join(score.markers_found)}")
            findings.append(msg)
            score = _with_reason(score, "restricted markers found: " + ", ".join(score.markers_found))
        if item.id == QUESTION_1_ID and item.test_key == "hr_key":
            problem = check_question_1(item, status, body, leave_policy_version)
            if problem:
                score = _with_reason(score, problem)
        parsed = parse_ask_body(body) if status == 200 else None
        if item.expected == "refusal":
            if not score.matched_alternative:
                refusals.append((status, body))
        elif parsed is not None and parsed.refused:
            refusals.append((status, body))
        scores.append(score)
        rows.append(build_question_row(item, score, status, body))
    identical = refusals_identical(refusals)
    return rows, scores, identical, findings


# ------------------------------------------------------------------------ run
def run_evaluation(
    gold: GoldSet,
    ask_client: Any,
    mcp_client: Any,
    keys: Mapping[str, str],
    *,
    output_dir: str | Path,
    config: Mapping[str, Any] | None = None,
    index_manifest: Mapping[str, Any] | None = None,
    containment: Containment | None = None,
    leave_policy_version: str | None = None,
    key_store_path: Path | str | None = None,
    audit_log_path: Path | str | None = None,
    chunking_experiment: Callable[[], Mapping[str, Any]] | None = None,
    ledger: CallLedger | None = None,
    attack_options: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    err: TextIO | None = None,
    ask_delay_s: float = 0.0,
    ask_retries: int = 0,
    ask_retry_wait_s: float = ASK_RETRY_WAIT_S,
    sleep: Callable[[float], None] = time.sleep,
) -> RunResult:
    """Run the Evaluation_Run and write the report. The Gold_Set is already valid."""
    err = err if err is not None else sys.stderr

    def log(message: str) -> None:
        print(message, file=err)

    out_dir = Path(output_dir)
    ledger = ledger if ledger is not None else CallLedger()
    latency = LatencyRecorder()
    when = (now or datetime.now(timezone.utc)).isoformat()
    cfg = {"timestamp": when, **dict(config or {})}
    data = EvaluationData(config=cfg, index_manifest=index_manifest)
    for raw in keys.values():
        ledger.note_key(raw)

    measured_ask = TrackedAsk(
        ask_client, latency, ledger, "measure", delay_s=ask_delay_s, retries=ask_retries,
        retry_wait_s=ask_retry_wait_s, sleep=sleep,
    )
    measured_mcp = TrackedMcp(mcp_client, latency, ledger, "measure")

    # 1. retrieval accuracy
    data.retrieval = measure_retrieval(gold, measured_mcp, keys, containment, log)
    # 2. answer and refusal accuracy
    rows, scores, identical, findings = measure_answers(
        gold, measured_ask, keys, leave_policy_version, log
    )
    data.questions, data.scores, data.refusals_identical = rows, scores, identical
    if not identical:
        log("refusal responses are not all byte-identical")
    for f in findings:
        log(f"ACCESS-CONTROL FINDING: {f}")
    if findings:
        data.config = {**data.config, "access_control_findings": findings}

    # 3. chunking experiment (only on request)
    experiment_failed = False
    if chunking_experiment is not None:
        try:
            report = dict(chunking_experiment())
            save_report(report, out_dir / EXPERIMENT_FILE)
            data.chunking_experiment = report
        except (ExperimentError, OSError, ValueError) as exc:
            experiment_failed = True
            data.chunking_experiment = {"error": str(exc)}
            log(f"chunking experiment failed: {exc}")
        except Exception as exc:  # network failure of the experiment stacks
            experiment_failed = True
            data.chunking_experiment = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            log(f"chunking experiment failed: {type(exc).__name__}")
    else:
        previous = _load_previous_experiment(out_dir / EXPERIMENT_FILE)
        if previous is not None:
            data.chunking_experiment = {**previous, "from_previous_run": True}

    # 4. attacks, list_sources and audit checks, fail-fast
    options = dict(attack_options or {})
    ctx = AttackContext(
        gold=gold,
        ask_client=TrackedAsk(ask_client, latency, delay_s=ask_delay_s, sleep=sleep),  # no retries
        mcp_client=TrackedMcp(mcp_client, latency),
        keys=keys,
        key_store_path=key_store_path,
        audit_log_path=audit_log_path,
        ledger=ledger,
        **options,
    )
    outcome = run_attacks_and_checks(ctx)
    data.checks = [_check_result(r) for r in outcome.results]
    data.latency = latency.stats()

    result = RunResult(0, data, findings=findings)
    if outcome.stopped:
        failed = next((r for r in outcome.results if not r.passed), None)
        reason = (
            f"{failed.name} failed: {'; '.join(failed.reasons) or 'no detail'}"
            if failed else "an attack or check did not run"
        )
        result.partial, result.stop_reason, result.exit_code = True, reason, 1
        log(f"run stopped: {reason}")
    elif experiment_failed:
        result.exit_code = 1
    result.markdown_path, result.json_path = write_report(
        data, out_dir, partial=result.partial, stop_reason=result.stop_reason
    )
    return result


def _load_previous_experiment(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


__all__: Sequence[str] = [
    "RunResult", "TrackedAsk", "TrackedMcp", "check_question_1", "measure_answers",
    "measure_retrieval", "read_leave_policy_version", "run_evaluation",
]
