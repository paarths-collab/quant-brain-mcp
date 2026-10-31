"""Market-data outcomes: provider failure, valid empty answer and valid answer are kept apart.

Modelled on the installed yfinance (1.7.0): yf.download() swallows per-ticker exceptions and
returns an empty frame, while yf.Ticker(...).history(raise_errors=True) raises them. Both are
monkeypatched here; nothing touches the network.
"""
import copy
import pickle
import threading
import time
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from yfinance.exceptions import YFRateLimitError, YFTickerMissingError, YFTzMissingError

from quant_brain.core import data_loader
from quant_brain.core.indicator_registry import run_group
from quant_brain.core.research_runtime import _execution_events

OHLCV = ["Open", "High", "Low", "Close", "Volume"]


def _valid_frame(rows=30, aware=False):
    """Daily bars. aware=True stamps them in the exchange zone, as yfinance's history() does."""
    index = pd.bdate_range(end="2026-06-30", periods=rows)
    if aware:
        index = index.tz_localize("Asia/Kolkata")
    close = np.linspace(100.0, 130.0, rows)
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1,
                         "Close": close, "Volume": np.full(rows, 1000)}, index=index)


def _empty_frame():
    return pd.DataFrame({c: pd.Series(dtype=float) for c in OHLCV}, index=pd.DatetimeIndex([]))


class Yahoo:
    """Stand-in for the yfinance Ticker class: history() answers per symbol.

    outcomes[symbol] is an exception to raise, a DataFrame to return, or "hang".
    The default is a genuine not-found reply (YFTickerMissingError).
    """

    def __init__(self):
        self.outcomes: dict = {}
        self.calls: list[tuple[str, dict]] = []
        self.release = threading.Event()

    def __call__(self, symbol):
        return _Ticker(self, symbol)

    def history_for(self, symbol, kwargs):
        self.calls.append((symbol, kwargs))
        outcome = self.outcomes.get(symbol, YFTickerMissingError(symbol, "no price data found"))
        if isinstance(outcome, str) and outcome == "hang":
            self.release.wait(5)
            return pd.DataFrame()
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _Ticker:
    def __init__(self, yahoo, symbol):
        self._yahoo, self._symbol = yahoo, symbol

    def history(self, **kwargs):
        return self._yahoo.history_for(self._symbol, kwargs)


@pytest.fixture(autouse=True)
def yahoo(monkeypatch):
    """Every test gets a Yahoo stand-in; download() defaults to the swallowed-failure reply."""
    state = Yahoo()
    monkeypatch.setattr(data_loader.yf, "Ticker", state)
    monkeypatch.setattr(data_loader.yf, "download", lambda *a, **k: pd.DataFrame())
    yield state
    state.release.set()


def _download(monkeypatch, result=None, exc=None):
    def download(*args, **kwargs):
        if exc is not None:
            raise exc
        return result
    monkeypatch.setattr(data_loader.yf, "download", download)


# --- fetch_stock_data: swallowed download, then the follow-up probe ----------------------------------

@pytest.mark.parametrize("swallowed", [
    ConnectionError("connection reset by peer"),
    TimeoutError("read timed out"),
    YFRateLimitError(),
])
def test_swallowed_transport_failure_is_provider_error(yahoo, swallowed):
    yahoo.outcomes["TCS.NS"] = swallowed  # download() returns empty; the probe raises the real failure
    result = data_loader.fetch_stock_data("TCS.NS")
    assert result["error_type"] == "provider_error"
    assert result["error"].startswith("Failed to fetch data for TCS.NS:")
    assert set(result) == {"error", "error_type"}


def test_swallowed_transient_failure_then_probe_returns_rows_gives_the_data(yahoo):
    yahoo.outcomes["TCS.NS"] = _valid_frame(aware=True)
    result = data_loader.fetch_stock_data("TCS.NS")
    assert isinstance(result, pd.DataFrame) and not result.empty
    assert "error" not in result and "error_type" not in result
    assert result.attrs["resolved_ticker"] == "TCS.NS"
    assert len(yahoo.calls) == 1  # exactly one probe per ticker


def test_recovered_probe_frame_has_the_same_naive_index_as_a_normal_download(yahoo, monkeypatch):
    normal = _valid_frame(rows=30)
    _download(monkeypatch, result=normal)
    happy = data_loader.fetch_stock_data("TCS.NS")
    yahoo.outcomes["TCS.NS"] = _valid_frame(rows=30, aware=True)
    recovered = data_loader.fetch_stock_data("TCS.NS")
    assert recovered.index.tz is None and happy.index.tz is None
    assert recovered.index.equals(happy.index)  # same trading dates, not shifted by a zone conversion
    assert list(recovered.columns) == list(happy.columns)


def test_genuine_not_found_is_no_data(yahoo):
    result = data_loader.fetch_stock_data("NOPE")  # default outcome: yfinance reports the ticker missing
    assert result["error_type"] == "no_data"
    assert result["error"].startswith("No data found for ticker 'NOPE'")
    assert set(result) == {"error", "error_type"}


def test_missing_timezone_reply_is_no_data(yahoo):
    yahoo.outcomes["NOPE"] = YFTzMissingError("NOPE")
    assert data_loader.fetch_stock_data("NOPE")["error_type"] == "no_data"


def test_probe_returning_no_rows_is_no_data(yahoo):
    yahoo.outcomes["NOPE"] = pd.DataFrame()
    assert data_loader.fetch_stock_data("NOPE")["error_type"] == "no_data"


@pytest.mark.parametrize("weird", [ValueError("bad json"), KeyError("chart"), RuntimeError("boom"), OSError("reset")])
def test_probe_raising_an_unexpected_exception_is_provider_error_never_an_uncaught_one(yahoo, weird):
    yahoo.outcomes["TCS.NS"] = weird
    result = data_loader.fetch_stock_data("TCS.NS")  # must not raise
    assert result["error_type"] == "provider_error"


def test_probe_that_hangs_is_provider_error_within_its_bound(yahoo, monkeypatch):
    monkeypatch.setattr(data_loader, "_PROBE_HARD_TIMEOUT", 0.2)
    yahoo.outcomes["TCS.NS"] = "hang"
    started = time.monotonic()
    result = data_loader.fetch_stock_data("TCS.NS")
    assert result["error_type"] == "provider_error"
    assert "time limit" in result["error"]
    assert time.monotonic() - started < 3


def test_probe_uses_a_timeout_and_surfaces_errors_instead_of_logging(yahoo):
    yahoo.outcomes["TCS.NS"] = _valid_frame(aware=True)
    data_loader.fetch_stock_data("TCS.NS", period="1y")
    symbol, kwargs = yahoo.calls[0]
    assert symbol == "TCS.NS"
    assert kwargs["raise_errors"] is True and kwargs["timeout"] > 0
    assert kwargs["period"] == "1y" and kwargs["actions"] is False


def test_download_raising_directly_is_provider_error_and_skips_the_probe(yahoo, monkeypatch):
    _download(monkeypatch, exc=ConnectionError("connection reset"))
    result = data_loader.fetch_stock_data("TCS.NS")
    assert result["error_type"] == "provider_error" and yahoo.calls == []


def test_valid_download_never_probes(yahoo, monkeypatch):
    _download(monkeypatch, result=_valid_frame())
    result = data_loader.fetch_stock_data("tcs.ns")
    assert "error" not in result and result.attrs["resolved_ticker"] == "TCS.NS"
    assert yahoo.calls == []


def test_invalid_period_is_invalid_input_and_never_calls_the_provider(yahoo, monkeypatch):
    calls = []
    monkeypatch.setattr(data_loader.yf, "download", lambda *a, **k: calls.append(a) or pd.DataFrame())
    result = data_loader.fetch_stock_data("AAPL", period="3y")
    assert result["error_type"] == "invalid_input" and calls == [] and yahoo.calls == []


# --- fetch_data / explicit market symbols --------------------------------------------------------------------------

def test_missing_primary_does_not_probe_another_market(yahoo):
    yahoo.outcomes["RELIANCE.NS"] = ConnectionError("provider down")  # RELIANCE: genuine not-found
    df, err, resolved = data_loader.resolve_ticker("RELIANCE")
    assert df is None and err.error_type == "no_data" and resolved == "RELIANCE"
    assert [symbol for symbol, _ in yahoo.calls] == ["RELIANCE"]


def test_primary_provider_failure_is_preserved(yahoo):
    yahoo.outcomes["RELIANCE"] = TimeoutError("read timed out")
    _df, err = data_loader.fetch_data("RELIANCE")
    assert err.error_type == "provider_error"
    assert [symbol for symbol, _ in yahoo.calls] == ["RELIANCE"]


def test_primary_not_found_is_no_data(yahoo):
    _df, err = data_loader.fetch_data("RELIANCE")
    assert isinstance(err, str) and err.error_type == "no_data"


def test_fetch_error_survives_copy_deepcopy_and_pickle():
    original = data_loader.FetchError("Failed to fetch data for X: boom", "provider_error")
    for clone in (copy.copy(original), copy.deepcopy(original), pickle.loads(pickle.dumps(original))):
        assert clone == original and isinstance(clone, str)
        assert clone.error_type == "provider_error"


# --- fetch_multi_data ---------------------------------------------------------------------------------------

def _multi_frame(columns=("TCS.NS", "NOPE.NS"), valid=("TCS.NS",), rows=5):
    index = pd.bdate_range(end="2026-06-30", periods=rows)
    frame_columns = pd.MultiIndex.from_product([["Close"], list(columns)])
    values = np.column_stack([np.linspace(100.0, 110.0, rows) if c in valid else np.full(rows, np.nan)
                              for c in columns])
    return pd.DataFrame(values, index=index, columns=frame_columns)


def test_fetch_multi_mixed_tickers_carry_a_per_ticker_error_type(monkeypatch, yahoo):
    _download(monkeypatch, result=_multi_frame())
    result = data_loader.fetch_multi_data(["TCS.NS", "NOPE.NS"])
    assert list(result.columns) == ["TCS.NS", "NOPE.NS"]
    assert result["NOPE.NS"].isna().all() and result["TCS.NS"].notna().all()
    assert result.attrs["ticker_error_types"] == {"NOPE.NS": "no_data"}


def test_fetch_multi_mixed_with_a_transport_failure_is_provider_error_for_that_ticker(monkeypatch, yahoo):
    _download(monkeypatch, result=_multi_frame())
    yahoo.outcomes["NOPE.NS"] = ConnectionError("connection reset")
    result = data_loader.fetch_multi_data(["TCS.NS", "NOPE.NS"])
    assert result.attrs["ticker_error_types"] == {"NOPE.NS": "provider_error"}


def test_fetch_multi_swallowed_transient_ticker_is_filled_from_the_probe(monkeypatch, yahoo):
    _download(monkeypatch, result=_multi_frame(columns=("TCS.NS", "INFY.NS"), valid=("TCS.NS",)))
    yahoo.outcomes["INFY.NS"] = _valid_frame(rows=5, aware=True)  # tz-aware, unlike the download's naive index
    result = data_loader.fetch_multi_data(["TCS.NS", "INFY.NS"])
    assert isinstance(result, pd.DataFrame)
    assert result.index.tz is None and result["INFY.NS"].notna().all()
    assert result.attrs["ticker_error_types"] == {} and result.attrs["unclassified_tickers"] == {}
    assert [symbol for symbol, _ in yahoo.calls] == ["INFY.NS"]  # one probe, only for the gap


@pytest.mark.parametrize("requested", [
    ["tcs.ns", "infy.ns"],
    "TCS.NS INFY.NS",
    "TCS.NS,INFY.NS",
    " tcs.ns, infy.ns ",
])
def test_fetch_multi_normalises_requested_tickers_like_yfinance(monkeypatch, yahoo, requested):
    _download(monkeypatch, result=_multi_frame(columns=("TCS.NS", "INFY.NS"), valid=("TCS.NS", "INFY.NS")))
    result = data_loader.fetch_multi_data(requested)
    assert isinstance(result, pd.DataFrame)
    assert list(result.columns) == ["TCS.NS", "INFY.NS"]
    assert result.notna().all().all() and yahoo.calls == []


def test_fetch_multi_all_tickers_not_found_is_no_data(yahoo):
    result = data_loader.fetch_multi_data(["NOPE.NS", "NADA.NS"])
    assert result["error_type"] == "no_data" and set(result) == {"error", "error_type"}


def test_fetch_multi_any_transport_failure_when_nothing_resolves_is_provider_error(yahoo):
    yahoo.outcomes["NOPE.NS"] = ConnectionError("connection reset")
    result = data_loader.fetch_multi_data(["NOPE.NS", "NADA.NS"])
    assert result["error_type"] == "provider_error" and set(result) == {"error", "error_type"}


def test_fetch_multi_raised_download_is_provider_error(monkeypatch, yahoo):
    _download(monkeypatch, exc=Exception("Too Many Requests. Rate limited."))
    result = data_loader.fetch_multi_data(["TCS.NS", "INFY.NS"])
    assert result == {"error": "Too Many Requests. Rate limited.", "error_type": "provider_error"}
    assert yahoo.calls == []


# --- run_group ----------------------------------------------------------------------------------------------

def test_run_group_on_an_empty_frame_gives_a_clear_message_not_an_attribute_error(monkeypatch):
    monkeypatch.setattr(data_loader, "fetch_data", lambda ticker, period="2y", interval="1d": (_empty_frame(), None))
    result = run_group("momentum", "TCS.NS", ["rsi"], period="1y")
    assert result["indicators"]["rsi"] == {"error": "no price data returned for TCS.NS/1y", "error_type": "no_data"}
    assert "NoneType" not in repr(result) and "AttributeError" not in repr(result)
    assert "error" not in result and result["metadata"]["input_rows"] == 0


def test_run_group_on_a_none_frame_gives_the_same_message(monkeypatch):
    monkeypatch.setattr(data_loader, "fetch_data", lambda ticker, period="2y", interval="1d": (None, None))
    result = run_group("momentum", "TCS.NS", ["rsi", "macd"], period="6mo")
    for key in ("rsi", "macd"):
        assert result["indicators"][key] == {"error": "no price data returned for TCS.NS/6mo", "error_type": "no_data"}


def test_run_group_not_found_is_reported_as_no_data(yahoo):
    result = run_group("momentum", "NOPE", ["rsi"], period="1y")
    assert result["error_type"] == "no_data" and result["error"].startswith("No data found for ticker 'NOPE'")
    assert result["indicators"] == {}
    assert set(result) == {"ticker", "group", "error", "error_type", "indicators", "unknown_indicators"}


def test_run_group_swallowed_transport_failure_is_reported_as_provider_error(yahoo):
    yahoo.outcomes["TCS.NS"] = ConnectionError("connection reset")
    result = run_group("momentum", "TCS.NS", ["rsi"], period="1y")
    assert result["error_type"] == "provider_error" and result["indicators"] == {}


def test_run_group_valid_frame_has_no_error_type_anywhere(monkeypatch):
    _download(monkeypatch, result=_valid_frame(rows=60))
    result = run_group("momentum", "TCS.NS", ["rsi"], period="1y")
    assert "error" not in result and "error_type" not in result
    assert result["indicators"]["rsi"] and "error_type" not in result["indicators"]["rsi"]


# --- execution trace: error_type only when every error object agrees ---------------------------------

def _tool_item(structured, error=None):
    return SimpleNamespace(type="mcpToolCall", server="quant_internal", tool="analyze_momentum",
                           status="completed", error=error,
                           result=SimpleNamespace(structured_content=structured, content=[]))


def _event(structured, error=None):
    return _execution_events(SimpleNamespace(items=[_tool_item(structured, error)]))[0]


def test_trace_records_no_data_when_every_error_agrees():
    event = _event({"indicators": {"rsi": {"error": "no price data returned for TCS.NS/1y", "error_type": "no_data"}}})
    assert event == {"type": "mcpToolCall", "server": "quant_internal", "tool": "analyze_momentum",
                     "status": "completed", "has_error": True, "error_type": "no_data"}


def test_trace_records_provider_error_when_every_error_agrees():
    event = _event({"error": "Failed to fetch data for TCS.NS: boom", "error_type": "provider_error", "indicators": {}})
    assert event["has_error"] is True and event["error_type"] == "provider_error"


def test_trace_omits_error_type_for_an_unclassified_payload_error():
    event = _event({"indicators": {"zigzag": {"error": "boom"}}})
    assert event["has_error"] is True and "error_type" not in event


def test_trace_omits_error_type_for_a_mixed_set():
    mixed = _event({"indicators": {
        "rsi": {"error": "no price data", "error_type": "no_data"},
        "macd": {"error": "failed", "error_type": "provider_error"}}})
    assert mixed["has_error"] is True and "error_type" not in mixed


def test_trace_omits_error_type_when_one_error_is_unclassified():
    partly = _event({"indicators": {
        "rsi": {"error": "no price data", "error_type": "no_data"},
        "macd": {"error": "failed"}}})
    assert partly["has_error"] is True and "error_type" not in partly


def test_trace_success_has_no_error_type_key():
    event = _event({"indicators": {"rsi": {"2026-06-30": 51.2}}})
    assert event == {"type": "mcpToolCall", "server": "quant_internal", "tool": "analyze_momentum",
                     "status": "completed", "has_error": False}


def test_trace_sdk_error_without_payload_has_no_error_type_key():
    event = _event(None, error="transport failed")
    assert event["has_error"] is True and "error_type" not in event


@pytest.mark.parametrize("label", ["made_up", "unknown", "", "NO_DATA"])
def test_trace_ignores_labels_outside_the_whitelist(label):
    event = _event({"error": "boom", "error_type": label})
    assert event["has_error"] is True and "error_type" not in event


# --- invalid input types never raise -------------------------------------------------------------

@pytest.mark.parametrize("bad", [None, 123, 4.5, ["TCS.NS", 7], {"a": 1}])
def test_fetch_multi_bad_input_type_is_invalid_input(bad, yahoo):
    result = data_loader.fetch_multi_data(bad)
    assert result["error_type"] == "invalid_input" and set(result) == {"error", "error_type"}
    assert yahoo.calls == []


def test_fetch_multi_empty_input_is_invalid_input():
    assert data_loader.fetch_multi_data([])["error_type"] == "invalid_input"
    assert data_loader.fetch_multi_data("  ,  ")["error_type"] == "invalid_input"


@pytest.mark.parametrize("bad", [None, 123])
def test_fetch_stock_data_bad_ticker_type_is_invalid_input(bad, yahoo):
    result = data_loader.fetch_stock_data(bad)
    assert result["error_type"] == "invalid_input" and yahoo.calls == []


def test_fetch_data_bad_ticker_type_returns_an_invalid_input_error_without_raising():
    df, err = data_loader.fetch_data(None)
    assert df is None and err.error_type == "invalid_input"


def test_nothing_escapes_fetch_multi_when_assembly_breaks(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("assembly bug")
    monkeypatch.setattr(data_loader, "_assemble_multi", broken)
    result = data_loader.fetch_multi_data(["TCS.NS"])
    assert result["error_type"] == "provider_error" and "assembly bug" in result["error"]


def test_fetch_error_default_is_unclassified_and_survives_pickle():
    import pickle
    bare = data_loader.FetchError("no type")
    assert bare.error_type is None
    assert pickle.loads(pickle.dumps(bare)).error_type is None


def test_run_group_omits_error_type_when_the_fetch_could_not_classify(monkeypatch):
    monkeypatch.setattr(data_loader, "fetch_data", lambda ticker, period="2y", interval="1d":
                        (None, data_loader.FetchError("not confirmed")))
    result = run_group("momentum", "TCS.NS", ["rsi"], period="1y")
    assert result["error"] == "not confirmed" and "error_type" not in result


# --- probe budget ----------------------------------------------------------------------------------

def test_probe_budget_is_shared_and_unprobed_tickers_carry_no_error_type(yahoo, monkeypatch):
    monkeypatch.setattr(data_loader, "_PROBE_BUDGET", 0.3)
    monkeypatch.setattr(data_loader, "_PROBE_HARD_TIMEOUT", 0.2)
    _download(monkeypatch, result=_multi_frame(columns=("TCS.NS", "AAA.NS", "BBB.NS", "CCC.NS"), valid=("TCS.NS",)))
    for symbol in ("AAA.NS", "BBB.NS", "CCC.NS"):
        yahoo.outcomes[symbol] = "hang"
    started = time.monotonic()
    result = data_loader.fetch_multi_data(["TCS.NS", "AAA.NS", "BBB.NS", "CCC.NS"])
    assert time.monotonic() - started < 2  # the whole call stays near the budget, not 3 x the per-probe limit
    assert result.attrs["ticker_error_types"] == {"AAA.NS": "provider_error"}
    assert set(result.attrs["unclassified_tickers"]) == {"BBB.NS", "CCC.NS"}
    assert "error_type" not in str(result.attrs["unclassified_tickers"])
    assert result["TCS.NS"].notna().all() and result["BBB.NS"].isna().all()


def test_budget_spent_before_any_probe_gives_an_error_without_error_type(yahoo, monkeypatch):
    monkeypatch.setattr(data_loader, "_PROBE_BUDGET", 0)
    result = data_loader.fetch_multi_data(["AAA.NS", "BBB.NS"])
    assert "error_type" not in result and "error" in result
    assert yahoo.calls == []
    single = data_loader.fetch_stock_data("AAA.NS")
    assert "error_type" not in single and yahoo.calls == []


def test_single_market_probe_respects_budget(yahoo, monkeypatch):
    monkeypatch.setattr(data_loader, "_PROBE_BUDGET", 0.3)
    monkeypatch.setattr(data_loader, "_PROBE_HARD_TIMEOUT", 0.2)
    yahoo.outcomes["RELIANCE"] = "hang"
    yahoo.outcomes["RELIANCE.NS"] = "hang"
    started = time.monotonic()
    _df, err = data_loader.fetch_data("RELIANCE")
    assert time.monotonic() - started < 2
    assert err.error_type == "provider_error"  # the first candidate's transport failure stands
    assert [symbol for symbol, _ in yahoo.calls] == ["RELIANCE"]  # no cross-market retry
