"""Tests for bug H11: auto_adjust=False excluded dividends from every return.

yf.download(auto_adjust=False) returns raw Close prices; total return
computed from raw Close silently ignores dividend payouts, understating
every return/Sharpe/alpha figure for dividend-paying stocks. Audit measured
an 8.91pp gap on XLE (36.71% vs 45.62% true total return) over 2 years.

Every downstream consumer in this codebase reads df["Close"] directly (no
code references "Adj Close"), so switching auto_adjust=True makes "Close"
the dividend/split-adjusted price everywhere with no other code changes
needed.
"""

import os
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from quant_brain.core.data_loader import fetch_multi_data, fetch_stock_data


def _fake_yf_frame(periods=30):
    idx = pd.date_range("2024-01-01", periods=periods, freq="B")
    close = pd.Series(100.0 + np.arange(periods), index=idx)
    return pd.DataFrame(
        {"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1000}
    )


def test_fetch_stock_data_requests_auto_adjusted_prices():
    with patch("yfinance.download", return_value=_fake_yf_frame()) as mock_dl:
        fetch_stock_data("KO")
    assert mock_dl.call_args.kwargs["auto_adjust"] is True


def test_fetch_multi_data_requests_auto_adjusted_prices():
    frame = _fake_yf_frame()
    multi = pd.concat({"Close": frame["Close"]}, axis=1)
    with patch("yfinance.download", return_value=multi) as mock_dl:
        fetch_multi_data(["KO", "PEP"])
    assert mock_dl.call_args.kwargs["auto_adjust"] is True


def test_multiindex_columns_still_flatten_with_auto_adjust():
    """auto_adjust=True must not break the existing MultiIndex flattening path."""
    frame = _fake_yf_frame()
    multi_cols = pd.MultiIndex.from_product([frame.columns, ["KO"]])
    multi_df = frame.copy()
    multi_df.columns = multi_cols

    with patch("yfinance.download", return_value=multi_df):
        result = fetch_stock_data("KO")

    assert not isinstance(result, dict), f"expected a DataFrame, got error: {result}"
    assert not isinstance(result.columns, pd.MultiIndex)
    assert "Close" in result.columns


@pytest.mark.skipif(
    os.environ.get("QUANT_LIVE_MARKET_TESTS") != "1",
    reason="set QUANT_LIVE_MARKET_TESTS=1 to check the live market-data provider",
)
def test_dividend_paying_stock_total_return_includes_dividends_live():
    """Live smoke check: a known dividend payer's 2y total return must reflect
    dividends, not just raw price appreciation."""
    import yfinance as yf

    from quant_brain.core.data_loader import fetch_data

    raw = yf.download("KO", period="2y", auto_adjust=False, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    if raw.empty:
        pytest.skip("live provider returned no raw prices")

    df, err = fetch_data("KO")
    assert err is None and df is not None
    # Compare exactly the same observed trading dates. An unfinished provider row
    # with no Close must not become an endpoint or be forward-filled.
    paired = pd.concat([raw["Close"].rename("raw"), df["Close"].rename("adjusted")], axis=1)
    paired = paired.replace([np.inf, -np.inf], np.nan).dropna()
    paired = paired[(paired > 0).all(axis=1)]
    if len(paired) < 2:
        pytest.skip("live provider has fewer than two comparable valid closes")
    raw_return = float(paired["raw"].iloc[-1] / paired["raw"].iloc[0] - 1)
    adjusted_return = float(paired["adjusted"].iloc[-1] / paired["adjusted"].iloc[0] - 1)

    # Adjusted (dividend-inclusive) total return must be >= raw price-only
    # return for a stock that pays a regular dividend and did not cut it.
    assert adjusted_return >= raw_return - 1e-9
    assert adjusted_return > raw_return, (
        f"expected dividend-adjusted return ({adjusted_return:.4f}) to exceed "
        f"raw price return ({raw_return:.4f}) for a dividend payer over 2 years"
    )


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf, 0, -1])
def test_invalid_close_bars_are_removed_without_inventing_prices(bad):
    frame = _fake_yf_frame(4)
    frame.loc[frame.index[-1], "Close"] = bad
    with patch("yfinance.download", return_value=frame):
        result = fetch_stock_data("KO")
    assert len(result) == 3 and result["Close"].iloc[-1] == 102
    assert result.attrs["price_quality"]["dropped_close_rows"] == 1
    assert len(frame) == 4  # provider's frame is not modified


def test_all_invalid_closes_are_provider_failure_not_a_valid_security():
    frame = _fake_yf_frame(3); frame["Close"] = np.nan
    with patch("yfinance.download", return_value=frame):
        result = fetch_stock_data("TCS.NS")
    assert result["error_type"] == "provider_error"
    assert "no finite positive" in result["error"]


def test_probe_recovery_also_removes_missing_terminal_close():
    frame = _fake_yf_frame(3); frame.loc[frame.index[-1],"Close"] = np.nan
    with patch("yfinance.download",return_value=pd.DataFrame()), patch("quant_brain.core.data_loader._history_probe",return_value=frame):
        result = fetch_stock_data("KO")
    assert len(result) == 2 and result.attrs["price_quality"]["dropped_close_rows"] == 1


def test_multi_prices_keep_missing_bars_missing_and_reject_infinity():
    frame = pd.DataFrame({"KO":[100,np.inf,102],"PEP":[90,91,92]})
    with patch("yfinance.download",return_value=pd.concat({"Close":frame},axis=1)):
        result = fetch_multi_data(["KO","PEP"])
    assert pd.isna(result["KO"].iloc[1]) and result["KO"].iloc[0] == 100


# These cases exercise an explicitly opted-in provider through mocked responses.
import pytest

@pytest.fixture(autouse=True)
def enable_mocked_yahoo_provider(monkeypatch):
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
