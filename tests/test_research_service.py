"""Exercise real queue/workflow/storage with deterministic model boundaries."""
import asyncio
import threading
import time

import pytest

from quant_brain.core.instrument_resolver import (UNAVAILABLE, UNKNOWN, VALID, InstrumentCheck, StaticInstrumentResolver,
                                       SymbolCheckUnavailableError, UnsupportedSymbolError, YahooNseResolver)
from quant_brain.core.research_service import ResearchService
from quant_brain.core.research_store import ResearchStore


class EmptyRuntime:
    async def run(self, role, prompt):
        return {"summary": "No reliable evidence in this test", "outcome": "insufficient_evidence"}


class WaitingRuntime:
    def __init__(self):
        self.started = threading.Event()
        self.cleaned = threading.Event()

    async def run(self, role, prompt):
        self.started.set()
        try:
            await asyncio.Event().wait()
        finally:
            self.cleaned.set()


@pytest.fixture
def service(tmp_path):
    instance = ResearchService(ResearchStore(tmp_path / "jobs.sqlite3"), EmptyRuntime, timeout=3,
                               instrument_resolver=StaticInstrumentResolver(["TCS"]))
    yield instance
    instance.close()


def wait_terminal(service, job_id, owner="alice"):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = service.status(owner, job_id)
        if result.get("status") in {"completed", "failed", "cancelled"}:
            return result
        time.sleep(0.01)
    pytest.fail("Research worker did not reach terminal state")


def start(service, owner="alice", **kwargs):
    return service.start(owner, kwargs.pop("question", "Review this company"), kwargs.pop("tickers", ["tcs", "TCS.NS"]), **kwargs)


def test_complete_persists_report_and_hides_other_owners(service):
    job = start(service)
    assert job["tickers"] == ["TCS.NS"]
    assert wait_terminal(service, job["id"])["status"] == "completed"
    report = service.report("alice", job["id"])
    assert report["report"]["outcome"] == "insufficient_evidence"
    assert report["report"]["market"] == "NSE"
    assert report["report"]["invocation_count"] == 6
    assert report["events"]
    assert "events" not in service.status("alice", job["id"])
    stored = ResearchStore(service.store.path).get("alice", job["id"])
    assert stored["report"] == report["report"]
    for method in (service.status, service.report, service.cancel):
        assert method("bob", job["id"]) == {"error": "Research job not found"}


@pytest.mark.parametrize("changes", [
    {"question": " "}, {"question": "x" * 12001}, {"question": None},
    {"depth": "endless"}, {"tickers": []}, {"tickers": ["TCS.BO"]},
    {"tickers": ["../secrets"]}, {"tickers": ["TCS"] * 6},
    {"tickers": None}, {"tickers": "TCS"}, {"tickers": [123]},
])
def test_invalid_request_rejected_before_worker_creation(service, changes):
    with pytest.raises(ValueError):
        start(service, **changes)
    assert service._executor is None
    assert not service.store.path.exists()


def test_owner_required(service):
    with pytest.raises(ValueError, match="Authentication"):
        start(service, owner="")


def test_cancel_running_cleans_up_runtime(service):
    runtime = WaitingRuntime()
    service.runtime_factory = lambda: runtime
    job = start(service)
    assert runtime.started.wait(2)
    assert service.cancel("alice", job["id"])["status"] == "cancelled"
    assert runtime.cleaned.wait(2)
    service.close()
    assert service.report("alice", job["id"])["report"] is None
    assert service.status("alice", job["id"])["status"] == "cancelled"


def test_worker_lock_prevents_second_service_and_releases(service):
    first = start(service)
    wait_terminal(service, first["id"])
    other = ResearchService(ResearchStore(service.store.path), EmptyRuntime, instrument_resolver=StaticInstrumentResolver(["TCS"]))
    try:
        with pytest.raises(ValueError, match="already active"):
            start(other)
        service.close()
        job = start(other)
        assert wait_terminal(other, job["id"])["status"] == "completed"
    finally:
        other.close()


def test_queue_bound_per_owner_and_global(service):
    runtime = WaitingRuntime()
    service.runtime_factory = lambda: runtime
    first = start(service)
    assert runtime.started.wait(2)
    queued = start(service)
    with pytest.raises(ValueError, match="queue is full"):
        start(service)
    start(service, owner="bob")
    start(service, owner="bob")
    with pytest.raises(ValueError, match="queue is full"):
        start(service, owner="carol")
    assert service.cancel("alice", queued["id"])["status"] == "cancelled"
    replacement = start(service, owner="carol")
    assert replacement["status"] == "queued"
    service.cancel("alice", first["id"])


def test_timeout_cancels_runtime_and_returns_safe_error(service):
    runtime = WaitingRuntime()
    service.runtime_factory = lambda: runtime
    service.timeout = 0.05
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert result["status"] == "failed"
    assert result["stage"] == "timeout"
    assert "time budget" in result["error"]
    assert runtime.cleaned.is_set()


def test_provider_error_does_not_leak_credentials(service):
    class BrokenRuntime:
        async def run(self, role, prompt):
            raise RuntimeError("https://provider.example/?token=SECRET_PRIVATE_VALUE")

    service.runtime_factory = BrokenRuntime
    job = start(service)
    result = wait_terminal(service, job["id"])
    assert result["status"] == "failed"
    assert "SECRET_PRIVATE_VALUE" not in str(result)
    assert "provider.example" not in str(service.store.get("alice", job["id"]))


def test_startup_marks_old_pending_jobs_interrupted(service):
    stale = service.store.create("alice", "Previous question", ["TCS.NS"], "quick")
    service.store.update("alice", stale["id"], status="running")
    new_job = start(service)
    assert wait_terminal(service, new_job["id"])["status"] == "completed"
    assert service.status("alice", stale["id"])["stage"] == "interrupted"
    assert service.status("alice", stale["id"])["status"] == "failed"


def test_close_finalizes_queued_jobs(service):
    runtime = WaitingRuntime()
    service.runtime_factory = lambda: runtime
    active = start(service)
    assert runtime.started.wait(2)
    queued = start(service)
    service.close()
    assert service.status("alice", active["id"])["status"] == "cancelled"
    assert service.status("alice", queued["id"])["status"] == "failed"
    assert service.status("alice", queued["id"])["stage"] == "interrupted"


def test_closed_service_rejects_new_jobs_and_close_is_idempotent(service):
    service.close()
    service.close()
    with pytest.raises(ValueError, match="service is closed"):
        start(service)


def test_worker_entering_during_close_does_not_start_runtime(service, monkeypatch):
    # Pause a submitted worker before it registers its event loop. Shutdown's
    # running-task snapshot cannot see it, so the closing guard must stop it.
    entered = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    errors = []
    original_execute = service._execute
    runtime = WaitingRuntime()
    service.runtime_factory = lambda: runtime

    def delayed_execute(*args):
        entered.set()
        assert release.wait(3)
        return original_execute(*args)

    def close():
        try:
            service.close()
        except BaseException as exc:
            errors.append(exc)
        finally:
            closed.set()

    monkeypatch.setattr(service, "_execute", delayed_execute)
    job = start(service)
    assert entered.wait(2)
    closer = threading.Thread(target=close, daemon=True)
    closer.start()
    deadline = time.monotonic() + 2
    while not service._closing and time.monotonic() < deadline:
        time.sleep(0.005)
    assert service._closing
    release.set()
    assert closed.wait(2)
    closer.join()
    assert not errors
    assert not runtime.started.is_set()
    assert service.status("alice", job["id"])["stage"] == "interrupted"


# --- Pre-job NSE symbol validation -------------------------------------------------

class CountingResolver:
    """Resolver fake with a scripted status per symbol; records every lookup."""

    def __init__(self, statuses):
        self.statuses = statuses
        self.calls = []

    def check(self, symbol):
        self.calls.append(symbol)
        return InstrumentCheck(symbol, self.statuses.get(symbol, UNKNOWN))


def guarded_service(tmp_path, resolver):
    factory_calls = []

    def factory():
        factory_calls.append(1)
        return EmptyRuntime()

    return ResearchService(ResearchStore(tmp_path / "guarded.sqlite3"), factory, timeout=3,
                           instrument_resolver=resolver), factory_calls


def assert_nothing_created(service, factory_calls):
    assert factory_calls == []
    assert service._executor is None
    assert not service.store.path.exists()
    with service._guard:
        assert not service._futures


@pytest.mark.parametrize("raw", ["TCS", "tcs.ns", "RELIANCE.NS", " reliance "])
def test_valid_nse_symbols_are_accepted_and_normalized(service, raw):
    service.instrument_resolver = StaticInstrumentResolver(["TCS", "RELIANCE.NS"])
    job = start(service, tickers=[raw])
    expected = raw.strip().upper().removesuffix(".NS") + ".NS"
    assert job["tickers"] == [expected]
    assert wait_terminal(service, job["id"])["status"] == "completed"


def test_unknown_symbol_is_rejected_before_any_job_or_runtime(tmp_path):
    resolver = CountingResolver({})
    svc, factory_calls = guarded_service(tmp_path, resolver)
    try:
        with pytest.raises(UnsupportedSymbolError) as caught:
            svc.start("alice", "Review this company", ["AAPL"])
        assert caught.value.code == "unsupported_symbol"
        assert "AAPL.NS" in str(caught.value)
        assert "not supported" in str(caught.value)
        assert resolver.calls == ["AAPL.NS"]
        assert_nothing_created(svc, factory_calls)
    finally:
        svc.close()


def test_unknown_symbol_consumes_no_admission_slot(service):
    service.instrument_resolver = StaticInstrumentResolver(["TCS"])
    job = start(service)
    before = (service.store.active_count(), service.store.active_count("alice"))
    for _ in range(3):
        with pytest.raises(UnsupportedSymbolError):
            start(service, tickers=["AAPL"])
    assert (service.store.active_count(), service.store.active_count("alice")) == before
    wait_terminal(service, job["id"])


def test_mixed_list_is_rejected_as_a_whole(tmp_path):
    resolver = StaticInstrumentResolver(["TCS"])
    svc, factory_calls = guarded_service(tmp_path, resolver)
    try:
        with pytest.raises(UnsupportedSymbolError) as caught:
            svc.start("alice", "Compare", ["TCS", "FAKESYM"])
        assert "FAKESYM.NS" in str(caught.value)
        assert caught.value.symbols == ["FAKESYM.NS"]
        assert_nothing_created(svc, factory_calls)
    finally:
        svc.close()


def test_unavailable_check_fails_closed_with_distinct_error(tmp_path):
    resolver = CountingResolver({"TCS.NS": UNAVAILABLE})
    svc, factory_calls = guarded_service(tmp_path, resolver)
    try:
        with pytest.raises(SymbolCheckUnavailableError) as caught:
            svc.start("alice", "Review this company", ["TCS"])
        assert not isinstance(caught.value, UnsupportedSymbolError)
        assert caught.value.code == "symbol_check_unavailable"
        message = str(caught.value)
        assert "TCS.NS" in message and "provider unavailable" in message and "no research job was started" in message
        assert "Unknown NSE symbol" not in message
        assert_nothing_created(svc, factory_calls)
    finally:
        svc.close()


def test_unknown_outranks_unavailable_when_both_present(tmp_path):
    resolver = CountingResolver({"TCS.NS": UNAVAILABLE})
    svc, factory_calls = guarded_service(tmp_path, resolver)
    try:
        with pytest.raises(UnsupportedSymbolError):
            svc.start("alice", "Compare", ["TCS", "AAPL"])
        assert_nothing_created(svc, factory_calls)
    finally:
        svc.close()


def test_resolver_that_raises_fails_closed(tmp_path):
    class Exploding:
        def check(self, symbol):
            raise RuntimeError("provider blew up")

    svc, factory_calls = guarded_service(tmp_path, Exploding())
    try:
        with pytest.raises(SymbolCheckUnavailableError):
            svc.start("alice", "Review this company", ["TCS"])
        assert_nothing_created(svc, factory_calls)
    finally:
        svc.close()


@pytest.mark.parametrize("symbol", ["AAPL.US", "RELIANCE.BO", "^NSEI"])
def test_foreign_and_index_symbols_rejected_before_resolver_is_called(tmp_path, symbol):
    resolver = CountingResolver({"AAPL.NS": VALID})
    svc, factory_calls = guarded_service(tmp_path, resolver)
    try:
        with pytest.raises(ValueError, match="other markets are not supported") as caught:
            svc.start("alice", "Review this company", [symbol])
        assert not isinstance(caught.value, (UnsupportedSymbolError, SymbolCheckUnavailableError))
        assert resolver.calls == []
        assert_nothing_created(svc, factory_calls)
    finally:
        svc.close()


def test_duplicates_normalize_and_resolve_once(tmp_path):
    resolver = CountingResolver({"TCS.NS": VALID})
    svc, _ = guarded_service(tmp_path, resolver)
    try:
        job = svc.start("alice", "Review this company", ["tcs", "TCS.NS", " TCS "])
        assert job["tickers"] == ["TCS.NS"]
        assert resolver.calls == ["TCS.NS"]
        assert wait_terminal(svc, job["id"])["status"] == "completed"
    finally:
        svc.close()


def test_default_resolver_is_the_live_yahoo_resolver(tmp_path):
    svc = ResearchService(ResearchStore(tmp_path / "default.sqlite3"))
    assert isinstance(svc.instrument_resolver, YahooNseResolver)
