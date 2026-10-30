"""End-to-end research job lifecycle with a fake model and synthetic market data.

Everything runs through the real ResearchService / ResearchStore / run_research /
LangGraph code and the real RSI calculation. Only the model (ScriptedRuntime), Yahoo
(FakeMarketData) and official-site retrieval (FakeSourceFetcher) are fake, and the
every data-fetch function the quant path calls is monkeypatched, and a Python-socket guard
catches stray attempts (see tests/research_fakes.py).
"""
import contextlib
import importlib.util
import json
import re
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

import pytest

from quant_brain.core.http_security import authenticated_owner
from quant_brain.core.instrument_resolver import (UNAVAILABLE, InstrumentCheck, StaticInstrumentResolver,
                                       SymbolCheckUnavailableError, UnsupportedSymbolError)
from quant_brain.core.research_evaluation import evaluate_report
from quant_brain.core.research_runtime import ResearchConfigurationError, ResearchRuntimeError
from quant_brain.core.research_service import CONFIGURATION_ERROR, ResearchService
from quant_brain.core.research_store import ResearchStore
from quant_brain.core.research_workflow import ResearchReport
from tests.research_fakes import (SECRET, Gate, RecordingStore, RuntimeFactory,
                                  offline_environment, warm_up, wilder_rsi)

warm_up()  # slow imports happen at collection, not inside a job's time budget

GENERIC_ERROR = "Research failed: provider, tool, or evidence validation error. Check local runtime setup and retry."
TIMEOUT_ERROR = "Research time budget exceeded. Try quick mode or fewer companies."
NOT_FOUND = {"error": "Research job not found"}
AUTH_ERROR = {"error": "Authentication required for research jobs"}
QUEUE_FULL = "Research queue is full; wait for a job or cancel one"
INTERRUPTED = "Research interrupted by application restart; start a new job."
QUESTION = "Review TCS QUESTION-MARKER-4821 for a long-term view"
TERMINAL = {"completed", "failed", "cancelled"}
LEAKS = (SECRET, "provider.example", "Traceback", "QUESTION-MARKER-4821", "specialist in a personal NSE", "hunter2")


# --- fixtures and helpers ---------------------------------------------------------------

@pytest.fixture(autouse=True)
def offline():
    with offline_environment() as env:
        yield env
        assert env.network.attempts == [], "a network call was attempted"


@pytest.fixture
def make_service(tmp_path, offline):
    services = []

    def build(factory, *, timeout=60, valid=("TCS", "RELIANCE", "INFY"), store=None):
        store = store or RecordingStore(tmp_path / "jobs.sqlite3")
        service = ResearchService(store, factory, timeout=timeout, instrument_resolver=StaticInstrumentResolver(valid))
        services.append(service)
        return service

    yield build
    for service in services:
        service.close()


def wait_until(predicate, message, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    pytest.fail(message)


def wait_terminal(service, job_id, owner="alice"):
    wait_until(lambda: service.status(owner, job_id).get("status") in TERMINAL, "job did not reach a terminal state")
    return service.status(owner, job_id)


def settle(service):
    """Wait until the worker has fully unwound (not merely written a terminal status)."""
    def idle():
        with service._guard:
            return not service._running and not service._futures
    wait_until(idle, "worker did not go idle")


def start(service, owner="alice", tickers=("TCS",), depth="quick", question=QUESTION):
    return service.start(owner, question, list(tickers), depth)


def rows(path):
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    try:
        jobs = {r["id"]: dict(r) for r in connection.execute("SELECT * FROM research_jobs")}
        events = [dict(r) for r in connection.execute("SELECT * FROM research_events ORDER BY id")]
    finally:
        connection.close()
    return jobs, events


def gated_factory(market, role="company", **kwargs):
    """Factory whose runtimes all park at ``role`` on one shared gate; returns (gate, factory)."""
    gate = Gate()
    return gate, RuntimeFactory(market, block_at=role, gate=gate, **kwargs)


def wait_runtime_parked(factory, gate):
    wait_until(lambda: factory.created >= 1, "runtime was never constructed")
    assert gate.reached.wait(5), "runtime never reached the gate"


@contextlib.contextmanager
def as_owner(owner):
    token = authenticated_owner.set(owner)
    try:
        yield
    finally:
        authenticated_owner.reset(token)


@pytest.fixture
def use_service(monkeypatch):
    from quant_brain.core import research_service

    def install(service):
        monkeypatch.setattr(research_service, "get_research_service", lambda: service)
    return install


# --- success ------------------------------------------------------------------------------

def test_success_moves_queued_running_completed_with_ordered_stages_and_events(make_service, offline):
    factory = RuntimeFactory(offline.market)
    service = make_service(factory)
    job = start(service, depth="standard")
    assert job["status"] in {"queued", "running"}  # the worker may already have picked it up
    assert job["tickers"] == ["TCS.NS"] and job["depth"] == "standard" and job["error"] is None

    done = wait_terminal(service, job["id"])
    assert (done["status"], done["stage"], done["error"]) == ("completed", "completed", None)

    states = service.store.states(job["id"])
    assert states[0] == ("queued", "queued")
    assert states[1] == ("running", "initializing")
    assert states[-1] == ("completed", "completed")
    assert {status for status, _ in states[1:-1]} == {"running"}
    stages = list(dict.fromkeys(stage for _, stage in states))
    assert stages[:3] == ["queued", "initializing", "lead"]
    assert set(stages[3:5]) == {"company", "quant"}
    assert stages[5:] == ["skeptic", "auditor", "synthesizer", "completed"]

    events = service.report("alice", job["id"])["events"]
    assert [e["id"] for e in events] == sorted(e["id"] for e in events)
    labels = [(e["role"], e["payload"]["status"]) for e in events]
    assert len(labels) == 12 and labels[0] == ("lead", "running") and labels[-1] == ("synthesizer", "completed")
    for role in ("lead", "company", "quant", "skeptic", "auditor", "synthesizer"):
        assert labels.index((role, "running")) < labels.index((role, "completed"))
    after_analysts = max(labels.index(("company", "completed")), labels.index(("quant", "completed")))
    assert labels.index(("skeptic", "running")) > after_analysts
    _, persisted_events = rows(service.store.path)
    assert [e["role"] for e in persisted_events] == [role for role, _ in labels]


def test_success_report_has_claims_evidence_calculation_trace_and_retrievals(make_service, offline):
    factory = RuntimeFactory(offline.market)
    service = make_service(factory)
    job = start(service, depth="standard")
    wait_terminal(service, job["id"])
    runtime = factory.runtime

    result = service.report("alice", job["id"])
    assert result["status"] == "completed" and result["id"] == job["id"]
    report = ResearchReport.model_validate(result["report"])
    assert stored_report(service, job["id"]) == result["report"]

    assert (report.outcome, report.confidence, report.execution_status) == ("supported", "moderate", "observed_calls_passed")
    assert report.invocation_count == 6 and report.depth == "standard" and report.tickers == ["TCS.NS"]
    assert sorted(runtime.calls) == sorted(["lead", "company", "quant", "skeptic", "auditor", "synthesizer"])
    assert runtime.calls[0] == "lead" and runtime.calls[-2:] == ["auditor", "synthesizer"]

    assert [c.id for c in report.claims] == ["company_c1", "company_c2", "quant_c1"]
    assert report.verified_claim_ids == ["company_c1", "company_c2", "quant_c1"]
    assert report.verification_basis == "model_review"
    calculation = next(c for c in report.claims if c.kind == "calculation")
    assert calculation.method and "run_group" in calculation.method
    tool_evidence = next(e for e in report.evidence if e.id in calculation.evidence_ids)
    assert str(tool_evidence.url) == "urn:tool:quant_internal:analyze_momentum"
    assert tool_evidence.source_type == "market_data" and tool_evidence.published_at is None

    # The cited RSI is a REAL computation: recompute it independently from the same synthetic closes.
    closes = offline.market.frame("TCS.NS", "1y")["Close"].to_numpy()
    expected = wilder_rsi(closes)
    in_excerpt = float(re.search(r"RSI\(14\)=([0-9.]+)", tool_evidence.excerpt).group(1))
    in_claim = float(re.search(r" is ([0-9.]+) on ", calculation.text).group(1))
    assert in_excerpt == pytest.approx(expected, abs=0.01) and in_claim == pytest.approx(expected, abs=0.01)
    assert "2026-06-30" in tool_evidence.excerpt and "252 daily rows" in tool_evidence.excerpt
    assert [c["outcome"] for c in offline.market.calls] == ["ok"]

    assert report.execution_trace == [{"role": "quant", "tool_events": [
        {"type": "mcpToolCall", "server": "quant_internal", "tool": "analyze_momentum",
         "status": "completed", "has_error": False}]}]
    # Only the filing is fetched; the news item has no retrieval record and is flagged, not hidden.
    assert list(report.source_retrievals) == ["company_e1"]
    assert report.source_retrievals["company_e1"]["status"] == "retrieved"
    assert any("lacks server-retrieved text: company_e2" in w for w in report.warnings)
    assert any("not been independently attested" in w for w in report.warnings)
    assert report.disagreements == ["Scripted skeptic: one RSI reading says nothing about future returns."]


def stored_report(service, job_id, owner="alice"):
    return ResearchStore(service.store.path).get(owner, job_id)["report"]


def test_status_shows_stage_progress_and_report_is_not_ready_before_completion(make_service, offline):
    gate, factory = gated_factory(offline.market, role="auditor")
    service = make_service(factory)
    job = start(service)
    wait_runtime_parked(factory, gate)

    status = service.status("alice", job["id"])
    assert (status["status"], status["stage"], status["error"]) == ("running", "auditor", None)
    assert service.report("alice", job["id"]) == {"status": "running", "stage": "auditor", "error": None, "report": None}
    assert stored_report(service, job["id"]) is None

    gate.release()
    assert wait_terminal(service, job["id"])["status"] == "completed"
    assert service.report("alice", job["id"])["report"]["outcome"] == "supported"


def test_queued_job_waits_behind_active_job_and_has_no_report(make_service, offline):
    gate, factory = gated_factory(offline.market)
    service = make_service(factory)
    first = start(service)
    wait_runtime_parked(factory, gate)
    second = start(service)

    assert second["status"] == "queued" and second["stage"] == "queued"
    assert service.report("alice", second["id"]) == {"status": "queued", "stage": "queued", "error": None, "report": None}
    gate.release()
    assert wait_terminal(service, first["id"])["status"] == "completed"
    assert wait_terminal(service, second["id"])["status"] == "completed"

    order = [(h["job_id"], h["status"]) for h in service.store.history if h["op"] == "update"]
    assert order.index((first["id"], "completed")) < order.index((second["id"], "running"))


# --- failure mid-way --------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["company", "quant", "auditor", "synthesizer"])
def test_role_failure_fails_job_safely_and_leaves_worker_and_other_owners_intact(make_service, offline, role):
    good = RuntimeFactory(offline.market)
    service = make_service(good)
    bob = start(service, owner="bob")
    wait_terminal(service, bob["id"], "bob")
    bob_before = (service.status("bob", bob["id"]), service.report("bob", bob["id"]))

    sibling = {"company": "quant", "quant": "company"}.get(role)
    failing = RuntimeFactory(offline.market, fail_on=(role, 1), block_at=sibling or ())
    service.runtime_factory = failing
    job = start(service)
    result = wait_terminal(service, job["id"])
    settle(service)

    assert (result["status"], result["stage"], result["error"]) == ("failed", "failed", GENERIC_ERROR)
    assert service.report("alice", job["id"]) == {"status": "failed", "stage": "failed", "error": GENERIC_ERROR, "report": None}
    jobs, events = rows(service.store.path)
    assert jobs[job["id"]]["report"] is None and jobs[job["id"]]["error"] == GENERIC_ERROR
    row = jobs[job["id"]]  # the question column legitimately holds the user's own question; nothing else may
    dump = json.dumps([row["status"], row["stage"], row["error"], row["report"], [e for e in events if e["job_id"] == job["id"]]])
    for leak in LEAKS:
        assert leak not in dump
    mine = [(e["role"], json.loads(e["payload"])["status"]) for e in events if e["job_id"] == job["id"]]
    assert (role, "running") in mine and (role, "completed") not in mine

    runtime = failing.runtime
    assert runtime.in_flight == set()
    if sibling:  # the parallel branch must be cancelled, not left running
        assert runtime.cancelled_roles == {sibling}
    assert "synthesizer" not in runtime.calls or role == "synthesizer"

    # Other owners' jobs are untouched, and the single worker is not wedged.
    assert (service.status("bob", bob["id"]), service.report("bob", bob["id"])) == bob_before
    service.runtime_factory = good
    later = start(service)
    assert wait_terminal(service, later["id"])["status"] == "completed"
    assert service.report("alice", later["id"])["report"]["outcome"] == "supported"


# --- provider failure vs valid-empty market data ----------------------------------------------

def run_to_report(make_service, offline, tickers=("TCS",), **factory_kwargs):
    service = make_service(RuntimeFactory(offline.market, **factory_kwargs))
    job = start(service, tickers=tickers, depth="standard")
    assert wait_terminal(service, job["id"])["status"] == "completed"
    return service, ResearchReport.model_validate(service.report("alice", job["id"])["report"])


def assert_no_calculation_in(report):
    assert [c for c in report.claims if c.kind == "calculation"] == []
    assert not any(str(e.url).startswith("urn:tool:") for e in report.evidence)
    assert not any("RSI" in c.text for c in report.claims)
    assert evaluate_report(report)["automatic"]["calculation_method_coverage"] is None  # no denominator, not 1.0


def test_provider_failure_is_a_failed_tool_call_never_a_zero_or_empty_success(make_service, offline):
    offline.market.mode = "provider_error"
    _, report = run_to_report(make_service, offline)
    assert [c["outcome"] for c in offline.market.calls] == ["error"]
    assert_no_calculation_in(report)
    assert report.execution_trace[0]["tool_events"] == [
        {"type": "mcpToolCall", "server": "quant_internal", "tool": "analyze_momentum", "status": "completed",
         "has_error": True, "error_type": "provider_error"}]
    assert report.execution_status == "partial_failure"
    assert (report.outcome, report.confidence) == ("mixed", "low")
    assert report.summary.startswith("Partial research")
    assert any("Market data provider failed for TCS.NS" in w for w in report.warnings)
    assert any("Execution was partial: 1 of 1 observed MCP calls failed" in w for w in report.warnings)
    assert not any("valid but empty" in w for w in report.warnings)
    assert evaluate_report(report)["automatic"]["tool_call_success_rate"] == 0.0


def test_valid_empty_market_data_is_reported_as_empty_not_as_a_provider_failure(make_service, offline):
    offline.market.mode = "empty"
    _, report = run_to_report(make_service, offline)
    assert [(c["outcome"], c["rows"]) for c in offline.market.calls] == [("empty", 0)]
    assert_no_calculation_in(report)
    assert any("valid but empty price history (0 rows) for TCS.NS" in w for w in report.warnings)
    assert not any("provider failed" in w.lower() for w in report.warnings)
    assert (report.outcome, report.confidence) == ("mixed", "low")
    # The empty answer is an error object with error_type "no_data" (per-indicator, from run_group),
    # so has_error stays True but the trace tells it apart from a provider failure.
    # FakeMarketData hands back the classified outcome directly, so it does not exercise the
    # real per-ticker probe; tests/test_market_data_outcomes.py covers that.
    event = report.execution_trace[0]["tool_events"][0]
    assert event["has_error"] is True and event["error_type"] == "no_data"
    assert report.execution_status == "partial_failure"


def test_runtime_sees_different_payloads_for_failed_and_empty_providers(offline):
    from quant_brain.core.indicator_registry import run_group

    offline.market.modes = {"INFY.NS": "provider_error", "RELIANCE.NS": "empty"}
    failed = run_group("momentum", "INFY.NS", ["rsi"], period="1y")
    empty = run_group("momentum", "RELIANCE.NS", ["rsi"], period="1y")
    healthy = run_group("momentum", "TCS.NS", ["rsi"], period="1y")
    assert failed["error"] == "Failed to fetch data for INFY.NS: provider failed" and failed["indicators"] == {}
    assert "error" not in empty and empty["metadata"]["input_rows"] == 0
    assert healthy["metadata"]["input_rows"] == 252 and healthy["indicators"]["rsi"]
    assert [c["outcome"] for c in offline.market.calls] == ["error", "empty", "ok"]


def test_partial_provider_failure_keeps_the_good_calculation_but_downgrades_the_report(make_service, offline):
    offline.market.modes = {"INFY.NS": "provider_error"}
    _, report = run_to_report(make_service, offline, tickers=("TCS", "INFY"))
    assert [c.id for c in report.claims if c.kind == "calculation"] == ["quant_c1"]
    assert "TCS.NS" in report.claims[-1].text and not any("INFY.NS 14-day RSI" in c.text for c in report.claims)
    assert report.execution_status == "partial_failure"
    assert any("Execution was partial: 1 of 2" in w for w in report.warnings)
    assert any("Market data provider failed for INFY.NS" in w for w in report.warnings)
    assert (report.outcome, report.confidence) == ("mixed", "low")


def test_failed_uncited_source_retrieval_is_recorded_without_hiding_it(make_service, offline):
    _, report = run_to_report(make_service, offline, include_failed_source=True)
    failed = report.source_retrievals["company_e3"]
    assert failed["status"] == "failed" and failed["reason"] == "Source HTTP 503"
    assert any("Server source retrieval failed for evidence: company_e3" in w for w in report.warnings)
    assert report.outcome == "supported"  # an uncited failed source does not by itself downgrade the claims


# --- cancellation ---------------------------------------------------------------------------------

def test_cancel_while_queued_prevents_the_job_from_ever_running(make_service, offline):
    gate, factory = gated_factory(offline.market)
    service = make_service(factory)
    first = start(service)
    wait_runtime_parked(factory, gate)
    queued = start(service)

    cancelled = service.cancel("alice", queued["id"])
    assert (cancelled["status"], cancelled["stage"]) == ("cancelled", "cancelled")
    gate.release()
    assert wait_terminal(service, first["id"])["status"] == "completed"
    settle(service)

    assert factory.created == 1  # the cancelled job never got a runtime
    assert service.store.states(queued["id"]) == [("queued", "queued"), ("cancelled", "cancelled")]
    assert service.report("alice", queued["id"]) == {"status": "cancelled", "stage": "cancelled", "error": None, "report": None}
    _, events = rows(service.store.path)
    assert all(e["job_id"] != queued["id"] for e in events)


def test_cancel_while_running_stops_the_graph_cleans_up_and_stays_cancelled(make_service, offline):
    gate, factory = gated_factory(offline.market, role="auditor")
    service = make_service(factory)
    job = start(service)
    wait_runtime_parked(factory, gate)
    runtime = factory.runtime

    cancelled = service.cancel("alice", job["id"])
    assert (cancelled["status"], cancelled["stage"], cancelled["error"]) == ("cancelled", "cancelled", None)
    assert runtime.cancelled.wait(5)
    settle(service)

    assert runtime.cancelled_roles == {"auditor"} and runtime.in_flight == set()
    assert sorted(runtime.calls) == ["auditor", "company", "quant"]  # nothing ran after the cancel
    cancel_index = next(i for i, s in enumerate(service.store.states(job["id"])) if s == ("cancelled", "cancelled"))
    assert set(service.store.states(job["id"])[cancel_index:]) == {("cancelled", "cancelled")}
    jobs, _ = rows(service.store.path)
    assert jobs[job["id"]]["report"] is None and jobs[job["id"]]["error"] is None
    service.close()  # shutdown recovery must not rewrite a cancelled job
    assert service.status("alice", job["id"])["status"] == "cancelled"
    assert service.report("alice", job["id"])["report"] is None


def test_cancel_after_completion_is_a_noop(make_service, offline):
    service = make_service(RuntimeFactory(offline.market))
    job = start(service)
    wait_terminal(service, job["id"])
    before = service.report("alice", job["id"])

    result = service.cancel("alice", job["id"])
    assert (result["status"], result["stage"]) == ("completed", "completed")
    assert service.report("alice", job["id"]) == before
    assert service.status("alice", job["id"])["status"] == "completed"
    assert {h["status"] for h in service.store.history if h["job_id"] == job["id"]}.issuperset({"completed"})
    assert service.store.history[-1]["status"] == "completed"


def test_cancel_twice_is_idempotent(make_service, offline):
    gate, factory = gated_factory(offline.market)
    service = make_service(factory)
    job = start(service)
    wait_runtime_parked(factory, gate)
    first = service.cancel("alice", job["id"])
    second = service.cancel("alice", job["id"])
    assert (first["status"], second["status"]) == ("cancelled", "cancelled")
    assert second["stage"] == "cancelled" and second["error"] is None
    assert factory.runtime.cancelled.wait(5)
    settle(service)
    assert service.status("alice", job["id"])["status"] == "cancelled"


def test_cancel_by_another_owner_or_unknown_id_is_refused_and_changes_nothing(make_service, offline):
    gate, factory = gated_factory(offline.market)
    service = make_service(factory)
    job = start(service)
    wait_runtime_parked(factory, gate)

    assert service.cancel("bob", job["id"]) == NOT_FOUND
    assert service.cancel("alice", "no-such-job") == NOT_FOUND
    assert service.status("alice", job["id"])["status"] == "running"
    assert not factory.runtime.cancelled.is_set()
    assert service.cancel("alice", job["id"])["status"] == "cancelled"


def test_cancel_during_runtime_construction_never_reaches_the_model(make_service, offline):
    entered, proceed = threading.Event(), threading.Event()

    def slow_construction():
        entered.set()
        assert proceed.wait(5)

    factory = RuntimeFactory(offline.market, on_create=slow_construction)
    service = make_service(factory)
    job = start(service)
    assert entered.wait(5)
    assert service.status("alice", job["id"])["status"] == "running"

    assert service.cancel("alice", job["id"])["status"] == "cancelled"
    proceed.set()
    settle(service)

    status = service.status("alice", job["id"])
    assert (status["status"], status["stage"], status["error"]) == ("cancelled", "cancelled", None)
    assert factory.runtime.calls == []  # the model was never called
    assert service.report("alice", job["id"])["report"] is None
    assert {s for s in service.store.states(job["id"])[-2:]} == {("cancelled", "cancelled")}


def test_cancel_landing_between_the_precheck_and_the_running_update_never_builds_a_runtime(make_service, offline, monkeypatch):
    factory = RuntimeFactory(offline.market)
    service = make_service(factory)
    original_update, fired = service.store.update, []

    def update(owner, job_id, **kwargs):
        if kwargs.get("status") == "running" and not fired:
            fired.append(job_id)
            service.cancel(owner, job_id)  # lands after work() saw "queued", before it writes "running"
        return original_update(owner, job_id, **kwargs)

    monkeypatch.setattr(service.store, "update", update)
    job = start(service)
    assert wait_terminal(service, job["id"])["status"] == "cancelled"
    settle(service)

    assert fired == [job["id"]]
    assert factory.created == 0, "runtime was constructed for a job that was already cancelled"
    assert service.report("alice", job["id"])["report"] is None
    _, events = rows(service.store.path)
    assert events == []


# --- timeout --------------------------------------------------------------------------------------

def test_job_timeout_fails_with_timeout_stage_and_cancels_the_runtime(make_service, offline):
    factory = RuntimeFactory(offline.market, delay_at="company", delay=60)
    service = make_service(factory, timeout=0.75)
    job = start(service)
    result = wait_terminal(service, job["id"])
    settle(service)

    assert (result["status"], result["stage"], result["error"]) == ("failed", "timeout", TIMEOUT_ERROR)
    runtime = factory.runtime
    assert runtime.cancelled_roles == {"company"} and runtime.in_flight == set()
    assert service.report("alice", job["id"]) == {"status": "failed", "stage": "timeout", "error": TIMEOUT_ERROR, "report": None}
    jobs, _ = rows(service.store.path)
    assert jobs[job["id"]]["report"] is None

    service.runtime_factory = RuntimeFactory(offline.market)  # the worker is not wedged
    service.timeout = 60
    assert wait_terminal(service, start(service)["id"])["status"] == "completed"


# --- restart recovery and the worker lock ----------------------------------------------------------

def seed_jobs(path):
    store = ResearchStore(path)
    made = {name: store.create("alice", "Earlier question", ["TCS.NS"], "quick")
            for name in ("queued", "running", "completed", "failed", "cancelled")}
    store.update("alice", made["running"]["id"], status="running", stage="auditor")
    store.update("alice", made["completed"]["id"], status="completed", stage="completed", report={"summary": "kept"})
    store.update("alice", made["failed"]["id"], status="failed", stage="failed", error="earlier failure")
    store.cancel("alice", made["cancelled"]["id"])
    return {name: job["id"] for name, job in made.items()}


def test_restart_fails_pending_jobs_as_interrupted_and_leaves_terminal_jobs_untouched(make_service, offline, tmp_path):
    path = tmp_path / "restart.sqlite3"
    ids = seed_jobs(path)
    untouched = {name: ResearchStore(path).get("alice", ids[name]) for name in ("completed", "failed", "cancelled")}

    service = make_service(RuntimeFactory(offline.market), store=RecordingStore(path))
    fresh = start(service)  # a new service recovers when it initializes, before admitting new work
    assert wait_terminal(service, fresh["id"])["status"] == "completed"

    for name in ("queued", "running"):
        status = service.status("alice", ids[name])
        assert (status["status"], status["stage"], status["error"]) == ("failed", "interrupted", INTERRUPTED)
        assert service.report("alice", ids[name])["report"] is None
    for name, before in untouched.items():
        assert ResearchStore(path).get("alice", ids[name]) == before


def test_constructing_a_service_does_no_filesystem_work(make_service, offline, tmp_path):
    path = tmp_path / "nested" / "lazy.sqlite3"
    service = make_service(RuntimeFactory(offline.market), store=RecordingStore(path))
    assert not path.parent.exists() and service._executor is None and service._file_lock is None


@pytest.mark.parametrize("method", ["status", "report", "cancel"])
def test_first_read_after_restart_reports_stale_jobs_as_interrupted(make_service, offline, tmp_path, method):
    path = tmp_path / "stale.sqlite3"
    ids = seed_jobs(path)
    untouched = {name: ResearchStore(path).get("alice", ids[name]) for name in ("completed", "failed", "cancelled")}
    service = make_service(RuntimeFactory(offline.market), store=RecordingStore(path))

    first = getattr(service, method)("alice", ids["running"])  # no start() has happened yet
    assert first["status"] == "failed" and first["stage"] == "interrupted"
    assert first["error"] == INTERRUPTED
    assert service.status("alice", ids["queued"])["stage"] == "interrupted"
    assert service.report("alice", ids["running"])["report"] is None
    for name, before in untouched.items():
        assert ResearchStore(path).get("alice", ids[name]) == before
    assert wait_terminal(service, start(service)["id"])["status"] == "completed"  # the worker is usable afterwards


def test_reads_on_a_second_service_never_interrupt_a_live_workers_jobs(make_service, offline):
    gate, factory = gated_factory(offline.market)
    first = make_service(factory)
    job = start(first)
    wait_runtime_parked(factory, gate)

    second = make_service(RuntimeFactory(offline.market), store=ResearchStore(first.store.path))
    assert second.status("alice", job["id"])["status"] == "running"
    assert second.report("alice", job["id"])["status"] == "running"
    assert second.cancel("bob", job["id"]) == NOT_FOUND
    assert second._executor is None and second._file_lock is None  # it never took the lock
    assert first.status("alice", job["id"])["status"] == "running" and not factory.runtime.cancelled.is_set()

    gate.release()
    assert wait_terminal(first, job["id"])["status"] == "completed"


def test_second_service_on_the_same_database_is_refused_without_touching_active_jobs(make_service, offline):
    gate, factory = gated_factory(offline.market)
    first = make_service(factory)
    job = start(first)
    wait_runtime_parked(factory, gate)

    second_factory = RuntimeFactory(offline.market)
    second = make_service(second_factory, store=ResearchStore(first.store.path))
    with pytest.raises(ValueError, match="Research worker already active"):
        start(second, owner="bob")
    jobs, _ = rows(first.store.path)
    assert list(jobs) == [job["id"]]  # no row created, and no recovery marked the live job interrupted
    assert first.status("alice", job["id"])["status"] == "running"
    assert second._executor is None and second_factory.created == 0

    gate.release()
    wait_terminal(first, job["id"])
    first.close()
    assert wait_terminal(second, start(second, owner="bob")["id"], "bob")["status"] == "completed"


# --- owner scoping, MCP surface -----------------------------------------------------------------------

def test_other_owners_cannot_read_report_or_cancel_a_job(make_service, offline):
    service = make_service(RuntimeFactory(offline.market))
    job = start(service)
    wait_terminal(service, job["id"])
    snapshot = (service.status("alice", job["id"]), service.report("alice", job["id"]))

    for method in (service.status, service.report, service.cancel):
        assert method("bob", job["id"]) == NOT_FOUND
        assert method("bob", "no-such-job") == NOT_FOUND
    assert (service.status("alice", job["id"]), service.report("alice", job["id"])) == snapshot
    assert service.store.active_count("bob") == 0
    with pytest.raises(ValueError, match="Authentication required"):
        start(service, owner="")


def test_mcp_tools_drive_the_whole_lifecycle_for_the_authenticated_owner(make_service, offline, use_service):
    import quant_brain.mcp.server as server

    service = make_service(RuntimeFactory(offline.market))
    use_service(service)
    with as_owner("alice"):
        started = server.start_research(QUESTION, ["tcs"], "quick")
        assert started["status"] in {"queued", "running"} and started["tickers"] == ["TCS.NS"]
        job_id = started["id"]
        wait_until(lambda: server.get_research_status(job_id)["status"] in TERMINAL, "MCP job did not finish")
        status = server.get_research_status(job_id)
        assert set(status) == {"id", "status", "stage", "created", "updated", "tickers", "depth", "error"}
        assert (status["status"], status["stage"]) == ("completed", "completed")
        report = server.get_research_report(job_id)
        assert report["status"] == "completed" and report["report"]["outcome"] == "supported"
        assert ResearchReport.model_validate(report["report"]).invocation_count == 4
        assert server.cancel_research(job_id)["status"] == "completed"  # cancel after completion is a no-op
    with as_owner("bob"):
        for call in (server.get_research_status, server.get_research_report, server.cancel_research):
            assert call(job_id) == NOT_FOUND


def test_mcp_tools_without_an_authenticated_owner_return_the_authentication_error(make_service, offline, use_service):
    import quant_brain.mcp.server as server

    service = make_service(RuntimeFactory(offline.market))
    use_service(service)
    assert authenticated_owner.get() is None
    assert server.start_research(QUESTION, ["TCS"], "quick") == AUTH_ERROR
    for call in (server.get_research_status, server.get_research_report, server.cancel_research):
        assert call("any-job-id") == AUTH_ERROR
    assert not service.store.path.exists() and service._executor is None


# --- admission ----------------------------------------------------------------------------------------

def test_queue_limits_total_and_per_owner_reject_without_creating_a_job(make_service, offline, use_service):
    import quant_brain.mcp.server as server

    gate, factory = gated_factory(offline.market)
    service = make_service(factory)
    use_service(service)
    first = start(service)
    wait_runtime_parked(factory, gate)
    second = start(service)

    def row_count():
        return len(rows(service.store.path)[0])

    assert row_count() == 2
    with pytest.raises(ValueError, match=QUEUE_FULL):  # 2 per owner
        start(service)
    assert row_count() == 2
    start(service, owner="bob")
    start(service, owner="bob")
    assert (row_count(), service.store.active_count()) == (4, 4)
    with pytest.raises(ValueError, match=QUEUE_FULL):  # 4 in total
        start(service, owner="carol")
    with as_owner("carol"):
        assert server.start_research(QUESTION, ["TCS"], "quick") == {"error": QUEUE_FULL}
    assert (row_count(), factory.created) == (4, 1)

    assert service.cancel("alice", second["id"])["status"] == "cancelled"  # freeing a slot admits again
    assert start(service, owner="carol")["status"] == "queued"
    assert row_count() == 5
    service.cancel("alice", first["id"])


# --- symbol validation ----------------------------------------------------------------------------------

def assert_nothing_started(service, factory):
    assert factory.created == 0
    assert service._executor is None and not service._futures
    assert not service.store.path.exists()


def test_unknown_symbol_creates_no_job_and_no_runtime(make_service, offline, use_service):
    import quant_brain.mcp.server as server

    factory = RuntimeFactory(offline.market)
    service = make_service(factory)
    use_service(service)
    with pytest.raises(UnsupportedSymbolError) as caught:
        start(service, tickers=("AAPL",))
    assert caught.value.symbols == ["AAPL.NS"]
    with as_owner("alice"):
        result = server.start_research(QUESTION, ["AAPL"], "quick")
    assert result["code"] == "unsupported_symbol" and "AAPL.NS" in result["error"]
    assert_nothing_started(service, factory)


def test_unavailable_symbol_check_creates_no_job_and_no_runtime(make_service, offline, use_service):
    import quant_brain.mcp.server as server

    class Down:
        def check(self, symbol):
            return InstrumentCheck(symbol, UNAVAILABLE)

    factory = RuntimeFactory(offline.market)
    service = make_service(factory)
    service.instrument_resolver = Down()
    use_service(service)
    with pytest.raises(SymbolCheckUnavailableError):
        start(service)
    with as_owner("alice"):
        result = server.start_research(QUESTION, ["TCS"], "quick")
    assert result["code"] == "symbol_check_unavailable" and "no research job was started" in result["error"]
    assert_nothing_started(service, factory)


# --- configuration failure --------------------------------------------------------------------------------

def test_configuration_error_from_the_factory_surfaces_its_static_message_at_stage_configuration(make_service, offline):
    message = "Set QUANT_INTERNAL_TOKEN before enabling research"
    factory = RuntimeFactory(offline.market, raises=ResearchConfigurationError(message))
    service = make_service(factory)
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert (result["status"], result["stage"], result["error"]) == ("failed", "configuration", message)
    assert service.report("alice", job["id"]) == {"status": "failed", "stage": "configuration", "error": message, "report": None}
    assert service.store.states(job["id"])[1] == ("running", "initializing")
    assert factory.created == 0
    settle(service)
    service.runtime_factory = RuntimeFactory(offline.market)  # the worker is not wedged
    assert wait_terminal(service, start(service)["id"])["status"] == "completed"


def test_runtime_error_raised_during_a_role_is_shown_verbatim_but_is_not_a_configuration_error(make_service, offline):
    # ResearchRuntimeError messages are curated and safe (e.g. "Codex research exceeded its per-role time budget").
    assert issubclass(ResearchConfigurationError, ResearchRuntimeError) and issubclass(ResearchConfigurationError, ValueError)
    assert not issubclass(ResearchRuntimeError, ValueError)
    message = "Codex research exceeded its per-role time budget"
    service = make_service(RuntimeFactory(offline.market, fail_on=("quant", 1), fail_with=ResearchRuntimeError(message)))
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert (result["stage"], result["error"]) == ("failed", message)


def test_foreign_value_error_from_the_factory_is_never_surfaced(make_service, offline):
    leaky = ValueError("netloc 'op:hunter2@internal' contains invalid characters (QUANT_INTERNAL_MCP_URL)")
    service = make_service(RuntimeFactory(offline.market, raises=leaky))
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert (result["status"], result["stage"], result["error"]) == ("failed", "configuration", CONFIGURATION_ERROR)
    jobs, events = rows(service.store.path)
    dump = json.dumps([jobs, events])
    assert "hunter2" not in dump and "netloc" not in dump and "QUANT_INTERNAL_MCP_URL" not in dump


@pytest.mark.parametrize("variable,bad_value,secret,expected", [
    ("QUANT_INTERNAL_MCP_URL", "http://op:hunter2@127.0.0.1:8001/mcp", "hunter2",
     "QUANT_INTERNAL_MCP_URL must be an HTTP(S) URL without credentials, query or fragment"),
    ("QUANT_INTERNAL_MCP_URL", "http://[op:hunter2@host/mcp", "hunter2",
     "QUANT_INTERNAL_MCP_URL must be an HTTP(S) URL without credentials, query or fragment"),
    ("QUANT_INTERNAL_MCP_URL", "http://127.0.0.1:notaport/mcp", "notaport",
     "QUANT_INTERNAL_MCP_URL must be an HTTP(S) URL without credentials, query or fragment"),
    ("QUANT_CODEX_ROLE_TIMEOUT", "abc-secret-value", "abc-secret-value",
     "QUANT_CODEX_ROLE_TIMEOUT must be a number between 1 and 600 seconds"),
    ("QUANT_CODEX_ROLE_TIMEOUT", "9000", "9000", "QUANT_CODEX_ROLE_TIMEOUT must be a number between 1 and 600 seconds"),
])
def test_real_runtime_constructor_with_bad_environment_shows_only_the_static_message(make_service, offline, monkeypatch,
                                                                                      variable, bad_value, secret, expected):
    from quant_brain.core.research_runtime import CodexResearchRuntime

    monkeypatch.setenv(variable, bad_value)
    service = make_service(CodexResearchRuntime)
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert (result["status"], result["stage"], result["error"]) == ("failed", "configuration", expected)
    assert secret not in json.dumps(rows(service.store.path)[0][job["id"]])


def test_value_error_raised_after_construction_keeps_the_generic_message_and_leaks_nothing(make_service, offline):
    leaky = ValueError("QUANT_INTERNAL_MCP_URL=http://op:hunter2@internal/mcp is invalid")
    service = make_service(RuntimeFactory(offline.market, fail_on=("quant", 1), fail_with=leaky))
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert (result["status"], result["stage"], result["error"]) == ("failed", "failed", GENERIC_ERROR)
    jobs, events = rows(service.store.path)
    row = jobs[job["id"]]
    dump = json.dumps([row["status"], row["stage"], row["error"], row["report"], events])
    assert "hunter2" not in dump and "QUANT_INTERNAL_MCP_URL" not in dump


# --- initialization robustness ---------------------------------------------------------------------------------

def test_failed_initialization_releases_the_lock_so_a_later_call_can_retry(make_service, offline, monkeypatch):
    service = make_service(RuntimeFactory(offline.market))
    real, calls = service.store.recover_interrupted, []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("disk hiccup")
        return real()

    monkeypatch.setattr(service.store, "recover_interrupted", flaky)
    with pytest.raises(RuntimeError, match="disk hiccup"):
        start(service)
    assert service._executor is None and service._file_lock is None
    job = start(service)  # not "Research worker already active": our own lock was released
    assert wait_terminal(service, job["id"])["status"] == "completed"
    assert len(calls) == 2


def test_status_after_close_neither_relocks_nor_reinitializes(make_service, offline, monkeypatch):
    service = make_service(RuntimeFactory(offline.market))
    job = start(service)
    wait_terminal(service, job["id"])
    service.close()
    calls = []
    monkeypatch.setattr(service.store, "recover_interrupted", lambda: calls.append(1))
    assert service.status("alice", job["id"])["status"] == "completed"
    assert service.report("alice", job["id"])["status"] == "completed"
    assert service.cancel("alice", job["id"])["status"] == "completed"
    assert calls == [] and service._executor is None and service._file_lock is None
    other = make_service(RuntimeFactory(offline.market), store=ResearchStore(service.store.path))
    assert wait_terminal(other, start(other, owner="bob")["id"], "bob")["status"] == "completed"  # lock is free


def test_never_started_service_closed_then_read_does_not_take_the_lock(make_service, offline, tmp_path):
    service = make_service(RuntimeFactory(offline.market), store=RecordingStore(tmp_path / "unused.sqlite3"))
    service.close()
    assert service.status("alice", "x") == NOT_FOUND
    assert service._executor is None and service._file_lock is None


def test_concurrent_first_reads_recover_exactly_once(make_service, offline, tmp_path, monkeypatch):
    path = tmp_path / "concurrent.sqlite3"
    ids = seed_jobs(path)
    service = make_service(RuntimeFactory(offline.market), store=RecordingStore(path))
    real, calls = service.store.recover_interrupted, []

    def counted():
        calls.append(1)
        time.sleep(0.05)  # widen the window in which a second thread could race the first
        return real()

    monkeypatch.setattr(service.store, "recover_interrupted", counted)
    barrier, results = threading.Barrier(2), []

    def read(method):
        barrier.wait()
        results.append(getattr(service, method)("alice", ids["running"]))

    threads = [threading.Thread(target=read, args=(m,)) for m in ("status", "report")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 1 and len(results) == 2
    assert all(r["status"] == "failed" and r["stage"] == "interrupted" for r in results)


# --- store transitions -------------------------------------------------------------------------------------

@pytest.fixture
def store(tmp_path):
    return ResearchStore(tmp_path / "transitions.sqlite3")


def test_running_job_cannot_return_to_queued_and_unknown_statuses_are_rejected(store):
    job = store.create("alice", "Question", ["TCS.NS"], "quick")
    assert store.update("alice", job["id"], status="running")["status"] == "running"
    with pytest.raises(ValueError, match="cannot return to queued"):
        store.update("alice", job["id"], status="queued")
    with pytest.raises(ValueError, match="Invalid research job status"):
        store.update("alice", job["id"], status="paused")
    assert store.get("alice", job["id"])["status"] == "running"


@pytest.mark.parametrize("terminal", ["completed", "failed", "cancelled"])
def test_terminal_states_are_immutable(store, terminal):
    job = store.create("alice", "Question", ["TCS.NS"], "quick")
    store.update("alice", job["id"], status="running")
    store.update("alice", job["id"], status=terminal, stage=terminal, error=None if terminal != "failed" else "boom")
    before = store.get("alice", job["id"])

    for change in ({"status": "running"}, {"status": "queued"}, {"status": "completed", "report": {"late": True}},
                   {"status": "failed", "error": "late"}, {"stage": "other"}, {"error": "other"}, {"report": {"x": 1}}):
        assert store.update("alice", job["id"], **change) == before
    assert store.event("alice", job["id"], "late", {"x": 1}) == before
    assert store.cancel("alice", job["id"]) == before
    assert store.get("alice", job["id"]) == before


# --- the fake-report script ------------------------------------------------------------------------------

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/dev/run_fake_research_report.py'


def load_script():
    spec = importlib.util.spec_from_file_location("run_fake_research_report", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def no_other_data_source(monkeypatch):
    """Fail loudly if anything but the fake provider is used: Yahoo, or a subprocess source fetch."""
    from quant_brain.core import data_loader

    def forbidden(*args, **kwargs):
        raise AssertionError("a real data source was used")

    real_run = subprocess.run

    def only_git(command, *args, **kwargs):
        assert command[0] == "git", f"unexpected subprocess: {command[:2]}"
        return real_run(command, *args, **kwargs)

    monkeypatch.setattr(data_loader.yf, "download", forbidden)
    monkeypatch.setattr(subprocess, "run", only_git)


def test_fake_report_script_writes_labelled_sections_json_and_uses_only_the_fake_provider(tmp_path, monkeypatch, no_other_data_source):
    monkeypatch.chdir(tmp_path)
    out, raw = tmp_path / "out" / "report.md", tmp_path / "out" / "report.json"
    assert load_script().main(["--out", str(out), "--json", str(raw)]) == 0

    text = out.read_text(encoding="utf-8")
    assert text.splitlines()[0] == "# SIMULATION — fake model and synthetic market data; not research"
    assert re.search(r"Run date \(UTC\): \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", text)
    assert re.search(r"Git commit: (unavailable|[0-9a-f]{7,})", text)
    for heading in ("## Question & tickers", "## Sources", "## Calculations", "## Claims & verification",
                    "## Uncertainty", "### What was NOT verified", "## Execution trace summary"):
        assert heading in text
    assert "failed: Source HTTP 503" in text and "missing: no retrieval record" in text and "retrieved |" in text
    assert "urn:tool:quant_internal:analyze_momentum" in text and "RSI(14)=" in text
    assert "Independent recomputation" in text and "difference 0.0000" in text
    assert "Unverified claim ids: none" in text and "Verified claim ids: company_c1, company_c2, quant_c1" in text
    assert "| retrieved_source_coverage | 1/2 | 0.5 |" in text and "MISMATCH" not in text
    assert "Python-socket network attempts caught by the guard: 0; synthetic provider calls: 1;" in text

    payload = json.loads(raw.read_text(encoding="utf-8"))
    report = ResearchReport.model_validate(payload["report"])
    assert report.outcome == "supported" and payload["job"]["status"] == "completed"
    assert payload["scorecard"] == evaluate_report(report, latency_ms=payload["scorecard"]["operations"]["latency_ms"],
                                                    estimated_cost_usd=0.0)
    assert payload["network_attempts"] == [] and [c["outcome"] for c in payload["provider_calls"]] == ["ok"]
    assert payload["independent_recomputation"][0]["cited"] == pytest.approx(payload["independent_recomputation"][0]["recomputed"], abs=0.01)


def test_fake_report_script_prints_to_stdout_for_several_tickers_at_quick_depth(tmp_path, monkeypatch, capsys, no_other_data_source):
    monkeypatch.chdir(tmp_path)
    assert load_script().main(["--depth", "quick", "--tickers", "TCS", "RELIANCE"]) == 0
    text = capsys.readouterr().out
    assert text.startswith("# SIMULATION — fake model and synthetic market data; not research")
    assert "Tickers: TCS.NS, RELIANCE.NS" in text and "Depth: quick" in text
    assert text.count("### quant_c") == 2 and "synthetic provider calls: 2;" in text
    assert list(tmp_path.iterdir()) == []  # nothing is written unless --out / --json is given


def test_fake_report_script_rejects_invalid_input_with_a_clean_error_not_a_traceback(tmp_path, monkeypatch, capsys, no_other_data_source):
    monkeypatch.chdir(tmp_path)
    script = load_script()
    for argv in (["--tickers", *["TCS"] * 6], ["--tickers", "../etc"], ["--question", " "]):
        with pytest.raises(SystemExit) as caught:
            script.main(argv)
        assert caught.value.code == 2
        err = capsys.readouterr().err
        assert "usage:" in err and "error:" in err and "Traceback" not in err
    assert list(tmp_path.iterdir()) == []
