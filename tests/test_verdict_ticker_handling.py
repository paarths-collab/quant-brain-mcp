"""Tests for explicit symbols, unavailable legacy risk and optimizer ticker handling."""

from unittest.mock import patch

import numpy as np
import pandas as pd

from quant_brain.mcp.legacy import run_generate_optimized_verdict


def _ohlc(seed, periods=300, start=100.0):
    idx = pd.date_range("2023-01-02", periods=periods, freq="B")
    rng = np.random.default_rng(seed)
    close = pd.Series(start * np.exp(np.cumsum(rng.normal(0.0012, 0.010, periods))), index=idx)
    return pd.DataFrame(
        {
            "Open": close,
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Volume": 1_000_000,
        }
    )


def _fake_fetch_data(seed_by_resolved):
    """Build a fetch_stock_data stub keyed by the RESOLVED (suffixed) symbol."""

    def _stub(ticker, period="2y", interval="1d"):
        if ticker in seed_by_resolved:
            return _ohlc(seed_by_resolved[ticker])
        return {"error": f"No data found for ticker '{ticker}'."}

    return _stub


def test_explicit_nse_symbol_does_not_infer_benchmark_or_risk():
    stub = _fake_fetch_data({"RELIANCE.NS": 1})
    with patch("quant_brain.core.data_loader.fetch_stock_data", side_effect=stub) as fetch:
        result = run_generate_optimized_verdict(["reliance.ns"], 10000, "mvo")
    assert "error" not in result
    assert result["included_tickers"] == ["RELIANCE.NS"]
    assert result["benchmark_ticker"] is None
    assert result["risk_assessment"]["status"] == "unavailable"
    assert result["risk_assessment"]["one_day_var_95_amount"] is None
    assert [call.args[0] for call in fetch.call_args_list] == ["RELIANCE.NS"]


def test_case_variants_collapse_to_one_asset():
    """'aapl' and 'AAPL' must be treated as the SAME stock, not two assets."""
    stub = _fake_fetch_data({"AAPL": 1, "^GSPC": 2})
    with patch("quant_brain.core.data_loader.fetch_stock_data", side_effect=stub):
        result = run_generate_optimized_verdict(["aapl", "AAPL"], 10000, "mvo")

    assert "error" not in result
    weights = result["historical_weights"]
    assert len(weights) == 1, f"expected one collapsed asset, got {weights}"
    assert "AAPL" in weights


def test_failed_ticker_is_visible_not_silently_dropped():
    """A ticker that fails to fetch must be reported, not vanish silently."""
    stub = _fake_fetch_data({"AAPL": 1, "MSFT": 2, "^GSPC": 3})
    with patch("quant_brain.core.data_loader.fetch_stock_data", side_effect=stub):
        result = run_generate_optimized_verdict(["AAPL", "MSFT", "NOTREAL"], 10000, "mvo")

    assert "error" not in result
    assert result["requested_tickers"] == ["AAPL", "MSFT", "NOTREAL"]
    assert set(result["included_tickers"]) == {"AAPL", "MSFT"}
    excluded = result["excluded_tickers"]
    assert len(excluded) == 1
    assert excluded[0]["ticker"] == "NOTREAL"
    assert "error" in excluded[0]


def test_all_tickers_included_when_all_succeed():
    stub = _fake_fetch_data({"AAPL": 1, "MSFT": 2, "^GSPC": 3})
    with patch("quant_brain.core.data_loader.fetch_stock_data", side_effect=stub):
        result = run_generate_optimized_verdict(["AAPL", "MSFT"], 10000, "mvo")

    assert result["excluded_tickers"] == []
    assert set(result["included_tickers"]) == {"AAPL", "MSFT"}
