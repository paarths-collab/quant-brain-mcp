"""error_type passthrough at the call sites that rebuild loader errors.

The loader (quant_brain.core.data_loader) attaches error_type to its FetchError. Each caller
below builds its own error dict or record from that error, so it must carry
error_type forward when the loader classified the failure, and omit the key
when it did not. Every existing key and message stays as it was.
"""

import importlib

import pytest

from quant_brain.core.data_loader import INVALID_INPUT, NO_DATA, PROVIDER_ERROR, FetchError

CASES = [NO_DATA, PROVIDER_ERROR, INVALID_INPUT, None]


def _with_type(base: dict, error_type) -> dict:
    """Expected dict: `base` plus error_type only when the loader classified the failure."""
    return dict(base, error_type=error_type) if error_type is not None else dict(base)


def _err(ticker: str, error_type) -> FetchError:
    return FetchError(f"Failed to fetch data for {ticker}: boom", error_type)


@pytest.fixture
def fastmcp_server():
    return importlib.import_module("quant_brain.mcp.server")


@pytest.mark.parametrize("error_type", CASES, ids=lambda t: t or "unclassified")
def test_trade_plan_error_passes_error_type(monkeypatch, fastmcp_server, error_type):
    import quant_brain.core.data_loader as data_loader

    err = _err("AAA", error_type)
    monkeypatch.setattr(data_loader, "resolve_ticker", lambda t, period="2y", interval="1d": (None, err, t))

    result = fastmcp_server.build_trade_plan("AAA", 10000.0)

    assert result == _with_type({"error": str(err)}, error_type)


@pytest.mark.parametrize("error_type", CASES, ids=lambda t: t or "unclassified")
def test_strategy_module_error_passes_error_type(monkeypatch, fastmcp_server, error_type):
    err = _err("AAA", error_type)
    monkeypatch.setattr(fastmcp_server, "fetch_data", lambda ticker, period="2y", interval="1d": (None, err))

    result = fastmcp_server._run_strategy_module("AAA", "quant_brain.tools.strategies.macd_momentum", "run_strategy")

    assert result == _with_type({"error": str(err)}, error_type)


@pytest.mark.parametrize("error_type", CASES, ids=lambda t: t or "unclassified")
def test_optimized_verdict_excluded_ticker_passes_error_type(monkeypatch, error_type):
    import quant_brain.core.data_loader as data_loader
    import quant_brain.mcp.legacy as main

    err = _err("AAA", error_type)
    monkeypatch.setattr(data_loader, "resolve_ticker", lambda t, period="2y", interval="1d": (None, err, t))

    result = main.run_generate_optimized_verdict(["AAA"], 10000.0)

    assert result["error"] == "Could not fetch data for provided tickers."
    assert result["excluded_tickers"] == [_with_type({"ticker": "AAA", "error": str(err)}, error_type)]


@pytest.mark.parametrize("error_type", CASES, ids=lambda t: t or "unclassified")
def test_watchlist_failed_entry_passes_error_type(monkeypatch, error_type):
    import quant_brain.core.data_loader as data_loader
    from quant_brain.tools.trading.watchlist import scan_watchlist

    err = _err("AAA", error_type)
    monkeypatch.setattr(data_loader, "resolve_ticker", lambda t, period="2y", interval="1d": (None, err, t))

    result = scan_watchlist(["AAA"])

    assert result["failed"] == [_with_type({"ticker": "AAA", "error": str(err)}, error_type)]


@pytest.mark.parametrize("error_type", CASES, ids=lambda t: t or "unclassified")
def test_sector_index_trace_passes_error_type(monkeypatch, error_type):
    from quant_brain.tools.strategies import sector_pipeline

    def fake_fetch(ticker, period="2y", interval="1d"):
        return None, _err(ticker, error_type)

    monkeypatch.setattr(sector_pipeline, "fetch_data", fake_fetch)

    result = sector_pipeline.analyze_sector_intelligence(market="india", timeframe="1y")

    trace = [t for t in result["data_trace"] if t["stage"] == "sector_index"]
    assert trace, "expected failed sector index entries"
    first_sector, first_info = next(iter(sector_pipeline._pick_universe("india").items()))
    assert trace[0] == _with_type(
        {
            "stage": "sector_index",
            "sector": first_sector,
            "ticker": first_info["index"],
            "status": "failed",
            "error": str(_err(first_info["index"], error_type)),
        },
        error_type,
    )


@pytest.mark.parametrize("error_type", CASES, ids=lambda t: t or "unclassified")
def test_sector_stock_trace_passes_error_type(monkeypatch, error_type):
    from quant_brain.tools.strategies import sector_pipeline

    universe = sector_pipeline._pick_universe("india")
    first_sector = next(iter(universe))
    first_ticker = universe[first_sector]["tickers"][0]

    monkeypatch.setattr(
        sector_pipeline,
        "analyze_sector_intelligence",
        lambda market="india", timeframe="1y": {
            "sector_analytics": [{"sector": first_sector}],
            "data_trace": [],
        },
    )

    def fake_fetch(ticker, period="2y", interval="1d"):
        return None, _err(ticker, error_type)

    monkeypatch.setattr(sector_pipeline, "fetch_data", fake_fetch)

    result = sector_pipeline.find_sector_stock_pipeline(market="india", top_n_sectors=1, top_n_stocks=1)

    stock_trace = [t for t in result["data_trace"] if t["stage"] == "stock"]
    assert stock_trace[0] == _with_type(
        {
            "stage": "stock",
            "ticker": first_ticker,
            "status": "failed",
            "error": str(_err(first_ticker, error_type)),
        },
        error_type,
    )
