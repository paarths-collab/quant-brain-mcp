"""Live NSE resolver behaviour with the provider call injected; nothing here uses the network."""
import threading
import time

import pytest

from quant_brain.core.instrument_resolver import (UNAVAILABLE, UNKNOWN, VALID, InstrumentCheck, StaticInstrumentResolver, YahooNseResolver,
                                      SymbolCheckUnavailableError, UnsupportedSymbolError, verify_symbols)


class Provider:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, symbol, timeout):
        self.calls.append((symbol, timeout))
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def resolver(provider, **kwargs):
    return YahooNseResolver(fetch=provider, timeout=0.2, **kwargs)


def test_found_symbol_is_valid_with_display_name():
    provider = Provider({"name": "Tata Consultancy Services Limited"})
    result = resolver(provider).check("TCS.NS")
    assert (result.symbol, result.status, result.name) == ("TCS.NS", VALID, "Tata Consultancy Services Limited")
    assert provider.calls == [("TCS.NS", 0.2)]


def test_empty_answer_is_unknown():
    result = resolver(Provider(None)).check("AAPL.NS")
    assert result.status == UNKNOWN


@pytest.mark.parametrize("failure", [ConnectionError("down"), TimeoutError("slow"), RuntimeError("429"), KeyError("x")])
def test_provider_exception_is_unavailable_not_valid_or_unknown(failure):
    result = resolver(Provider(failure)).check("TCS.NS")
    assert result.status == UNAVAILABLE
    assert result.status not in (VALID, UNKNOWN)


def test_all_workers_hung_returns_unavailable_within_one_deadline():
    release = threading.Event()
    seen = []

    def hang(symbol, timeout):
        seen.append(threading.current_thread())
        release.wait(10)
        return {"name": "late"}

    live = YahooNseResolver(fetch=hang, timeout=0.1, grace=0.1)
    symbols = [f"S{i}.NS" for i in range(5)]
    started = time.monotonic()
    try:
        results = live.check_many(symbols)
        elapsed = time.monotonic() - started
        assert [r.status for r in results] == [UNAVAILABLE] * 5
        assert [r.symbol for r in results] == symbols
        assert elapsed < 1.0  # one shared deadline, not five sequential ones
        assert all(t.daemon for t in seen)  # a hung provider cannot block interpreter exit
        assert not live._valid
    finally:
        release.set()


def test_probes_run_in_parallel():
    def slow(symbol, timeout):
        time.sleep(0.3)
        return {"name": symbol}

    started = time.monotonic()
    results = YahooNseResolver(fetch=slow, timeout=2).check_many(["A.NS", "B.NS", "C.NS", "D.NS"])
    assert all(r.status == VALID for r in results)
    assert time.monotonic() - started < 0.9


def test_hung_probes_are_bounded_by_in_flight_slots():
    release = threading.Event()
    live = YahooNseResolver(fetch=lambda s, t: release.wait(10), timeout=0.05, grace=0.05, max_in_flight=2)
    try:
        assert [r.status for r in live.check_many(["A.NS", "B.NS"])] == [UNAVAILABLE] * 2
        started = time.monotonic()
        assert live.check("C.NS").status == UNAVAILABLE  # no free slot: refused immediately
        assert time.monotonic() - started < 0.04
    finally:
        release.set()


def test_valid_result_is_cached_until_ttl_expires():
    now = [100.0]
    provider = Provider({"name": "TCS"})
    live = resolver(provider, ttl=60, clock=lambda: now[0])
    assert live.check("TCS.NS").status == VALID
    assert live.check("TCS.NS").status == VALID
    assert len(provider.calls) == 1
    now[0] += 61
    assert live.check("TCS.NS").status == VALID
    assert len(provider.calls) == 2


def test_unavailable_is_not_cached():
    provider = Provider(ConnectionError("down"), {"name": "TCS"})
    live = resolver(provider)
    assert live.check("TCS.NS").status == UNAVAILABLE
    assert live.check("TCS.NS").status == VALID
    assert len(provider.calls) == 2


def test_unknown_is_not_cached_as_valid():
    provider = Provider(None, {"name": "NEWCO"})
    live = resolver(provider)
    assert live.check("NEWCO.NS").status == UNKNOWN
    assert live.check("NEWCO.NS").status == VALID
    assert len(provider.calls) == 2


def test_recaching_existing_key_at_capacity_keeps_other_live_entries():
    now = [0.0]
    live = resolver(Provider({"name": "x"}), ttl=100, max_entries=2, clock=lambda: now[0])
    live._remember(InstrumentCheck("A.NS", VALID))
    live._remember(InstrumentCheck("B.NS", VALID))
    live._remember(InstrumentCheck("B.NS", VALID, "refreshed"))
    assert set(live._valid) == {"A.NS", "B.NS"}
    live._remember(InstrumentCheck("A.NS", VALID))
    assert set(live._valid) == {"A.NS", "B.NS"}


def test_expired_entries_are_purged_on_insert():
    now = [0.0]
    live = resolver(Provider({"name": "x"}), ttl=10, max_entries=3, clock=lambda: now[0])
    live._remember(InstrumentCheck("OLD1.NS", VALID))
    live._remember(InstrumentCheck("OLD2.NS", VALID))
    now[0] = 5.0
    live._remember(InstrumentCheck("LIVE.NS", VALID))
    now[0] = 12.0  # OLD1/OLD2 expired, LIVE (expires 15) still valid
    live._remember(InstrumentCheck("NEW.NS", VALID))
    assert set(live._valid) == {"LIVE.NS", "NEW.NS"}


def test_cache_is_thread_safe_and_bounded():
    provider = Provider({"name": "x"})
    live = resolver(provider, max_entries=4)
    errors = []

    def work(n):
        try:
            for i in range(20):
                assert live.check(f"S{(n + i) % 10}.NS").status == VALID
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert len(live._valid) <= 4


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def json(self):
        if isinstance(self.body, BaseException):
            raise self.body
        return self.body


def chart(result=None, error=None):
    return {"chart": {"result": result, "error": error}}


NSE_META = {"exchangeName": "NSI", "longName": "Tata Consultancy Services Limited"}


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
    """Drive the default probe with canned Yahoo chart replies (no network)."""
    from quant_brain.core import data_loader
    from quant_brain.core.instrument_resolver import _yahoo_probe

    class FakeData:
        reply = None

        def get(self, url, params, timeout):
            assert url.endswith("/v8/finance/chart/TCS.NS") and timeout == 3
            if isinstance(self.reply, BaseException) and not isinstance(self.reply, ValueError):
                raise self.reply
            return FakeResponse(self.reply)

    data = FakeData()

    class FakeTicker:
        _data = data

        def __init__(self, symbol):
            pass

    monkeypatch.setattr(data_loader.yf, "Ticker", FakeTicker)

    def run(reply):
        data.reply = reply
        return _yahoo_probe("TCS.NS", 3)

    return run


def test_probe_explicit_not_found_is_unknown(probe):
    assert probe(chart(error={"code": "Not Found", "description": "No data found, symbol may be delisted"})) is None


def test_probe_nse_metadata_without_bars_is_valid(probe):
    # Halted/suspended listing: metadata present, quote block empty. Must not be "unknown".
    reply = chart([{"meta": NSE_META, "indicators": {"quote": [{}]}}])
    assert probe(reply) == {"name": "Tata Consultancy Services Limited"}


def test_probe_non_nse_exchange_is_unknown(probe):
    assert probe(chart([{"meta": {"exchangeName": "NMS", "longName": "Apple"}}])) is None


@pytest.mark.parametrize("reply", [
    chart(error={"code": "Unauthorized", "description": "Invalid Crumb"}),  # auth/crumb style reply
    chart(error="boom"),
    chart(result=None),
    chart(result=[]),
    chart([{"meta": {}}]),
    chart([{"meta": {"longName": "No exchange given"}}]),
    {"finance": {"error": {"code": "Unauthorized"}}},
    ValueError("not json"),
    ConnectionError("offline"),
    TimeoutError("slow"),
])
def test_probe_ambiguous_replies_and_failures_are_not_unknown_or_valid(probe, reply):
    with pytest.raises(Exception):
        probe(reply)


def test_probe_rate_limit_propagates(probe):
    from yfinance.exceptions import YFRateLimitError
    with pytest.raises(YFRateLimitError):
        probe(YFRateLimitError())


def test_resolver_maps_probe_outcomes_end_to_end(monkeypatch):
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
    replies = iter([chart([{"meta": NSE_META}]), chart(error={"code": "Not Found"}), chart(error={"code": "Unauthorized"})])
    from quant_brain.core import data_loader

    class Data:
        def get(self, url, params, timeout):
            return FakeResponse(next(replies))

    class T:
        _data = Data()

        def __init__(self, symbol):
            pass

    monkeypatch.setattr(data_loader.yf, "Ticker", T)
    live = YahooNseResolver(timeout=1)
    assert live.check("TCS.NS").status == VALID
    assert live.check("AAPL.NS").status == UNKNOWN
    assert live.check("HALTED.NS").status == UNAVAILABLE


def test_static_resolver_normalizes_and_records_calls():
    static = StaticInstrumentResolver(["tcs", "RELIANCE.NS"])
    assert static.check("TCS.NS").status == VALID
    assert static.check("RELIANCE.NS").status == VALID
    assert static.check("AAPL.NS").status == UNKNOWN
    assert static.calls == ["TCS.NS", "RELIANCE.NS", "AAPL.NS"]


def test_verify_symbols_error_types():
    assert [r.status for r in verify_symbols(StaticInstrumentResolver(["TCS"]), ["TCS.NS"])] == [VALID]
    with pytest.raises(UnsupportedSymbolError):
        verify_symbols(StaticInstrumentResolver([]), ["TCS.NS"])
    with pytest.raises(SymbolCheckUnavailableError):
        verify_symbols(resolver(Provider(ConnectionError())), ["TCS.NS"])


def test_verify_symbols_treats_mismatched_result_symbol_as_unavailable():
    class Wrong:
        def check(self, symbol):
            return InstrumentCheck("TCS.NS", VALID)  # answers about a different symbol

    with pytest.raises(SymbolCheckUnavailableError) as caught:
        verify_symbols(Wrong(), ["INFY.NS"])
    assert caught.value.symbols == ["INFY.NS"]


def test_verify_symbols_uses_batch_when_available_and_checks_length():
    class Batch:
        def check_many(self, symbols):
            return [InstrumentCheck(s, VALID) for s in symbols][:-1]

    with pytest.raises(SymbolCheckUnavailableError):
        verify_symbols(Batch(), ["A.NS", "B.NS"])
