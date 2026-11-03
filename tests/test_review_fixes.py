"""Regressions for review findings that were still present (no network access).

Ported from an earlier review branch onto the current package. Each test pins a
previously broken behavior: silent timeframe fallback, mismatched benchmark
windows and beta formulas, failing optimizers in falling markets, a Black-
Litterman prior built from a "best past performer" view, and chart-pack bugs.
"""

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from quant_brain.core.data_loader import VALID_PERIODS, period_covering


def _ohlc(seed=1, periods=300, drift=0.0006, vol=0.01, start="2023-01-02"):
    idx = pd.bdate_range(start, periods=periods)
    rng = np.random.default_rng(seed)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(drift, vol, periods))), index=idx)
    return pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1_000_000.0}
    )


# ----------------------------- sector timeframes -----------------------------


@pytest.mark.parametrize("period", sorted(VALID_PERIODS))
def test_canonical_periods_are_not_replaced(period):
    from quant_brain.tools.strategies.sector_pipeline import _normalize_timeframe

    assert _normalize_timeframe(period) == period


def test_every_alias_maps_to_a_supported_period():
    from quant_brain.tools.strategies.sector_pipeline import _TIMEFRAME_ALIASES, _normalize_timeframe

    assert set(_TIMEFRAME_ALIASES.values()) <= VALID_PERIODS
    assert _normalize_timeframe("6m") == "6mo"
    assert _normalize_timeframe("") == "1y"


@pytest.mark.parametrize("bad", ["garbage", "2m", "3y", "36m"])
def test_unsupported_timeframe_is_rejected_not_defaulted(bad):
    from quant_brain.tools.strategies.sector_pipeline import _normalize_timeframe

    with pytest.raises(ValueError, match="Unsupported timeframe"):
        _normalize_timeframe(bad)


@pytest.mark.parametrize("bad", [0, 11, True, "3"])
def test_pipeline_rejects_bad_counts(bad):
    from quant_brain.tools.strategies.sector_pipeline import find_sector_stock_pipeline

    with pytest.raises(ValueError, match="top_n_sectors"):
        find_sector_stock_pipeline(top_n_sectors=bad)


# ----------------------------- benchmark window and beta -----------------------------


def test_period_covering_matches_history_span():
    today = pd.Timestamp.today().normalize()
    assert period_covering(pd.bdate_range(end=today, periods=60)) == "3mo"
    assert period_covering(pd.bdate_range(end=today, periods=100)) == "6mo"
    assert period_covering(pd.bdate_range(end=today, periods=1200)) == "5y"
    assert period_covering(pd.bdate_range(end=today, periods=2400)) == "10y"
    assert period_covering(pd.DatetimeIndex([])) == "2y"


def test_benchmark_fetched_over_asset_window():
    from quant_brain.tools.intelligence.alpha_engine import calculate_alpha_metrics
    from quant_brain.tools.intelligence.engine import get_quant_analysis

    stock = _ohlc(2, periods=1200, start=pd.Timestamp.today().normalize() - pd.offsets.BDay(1199))
    calls = []

    def fake_fetch(ticker, period="2y", **_):
        calls.append(period)
        return _ohlc(3, periods=1200, start=stock.index[0]), None

    with patch("quant_brain.tools.intelligence.engine.fetch_data", side_effect=fake_fetch), patch(
        "quant_brain.tools.intelligence.alpha_engine.fetch_data", side_effect=fake_fetch
    ):
        get_quant_analysis(stock, benchmark_ticker="^GSPC")
        calculate_alpha_metrics(stock, benchmark_ticker="^GSPC")
    assert calls == ["5y", "5y"]


def test_quant_and_alpha_betas_agree():
    from quant_brain.tools.intelligence.alpha_engine import calculate_alpha_metrics
    from quant_brain.tools.intelligence.engine import get_quant_analysis

    bench = _ohlc(4, periods=400)
    stock = bench.copy()
    stock["Close"] = bench["Close"] * (1 + np.random.default_rng(5).normal(0, 0.004, len(bench))).cumprod()
    with patch("quant_brain.tools.intelligence.engine.fetch_data", return_value=(bench, None)), patch(
        "quant_brain.tools.intelligence.alpha_engine.fetch_data", return_value=(bench, None)
    ):
        assert get_quant_analysis(stock, "^GSPC")["beta"] == calculate_alpha_metrics(stock, "^GSPC")["beta"]


# ----------------------------- optimizers -----------------------------


def _verdict(drifts, method):
    from quant_brain.mcp import legacy

    frames = {name: _ohlc(i + 1, periods=600, drift=d) for i, (name, d) in enumerate(drifts.items())}

    def resolve(ticker, period="2y"):
        return frames[ticker.upper()].copy(), None, ticker.upper()

    with patch("quant_brain.core.data_loader.resolve_ticker", side_effect=resolve):
        return legacy.run_generate_optimized_verdict([t.lower() for t in frames], 10_000, method)


@pytest.mark.parametrize("method", ["mvo", "max_sharpe", "black_litterman"])
def test_max_sharpe_methods_fall_back_when_every_asset_declines(method):
    result = _verdict({"AAA": -0.002, "BBB": -0.0025, "CCC": -0.0015}, method)
    assert "error" not in result
    assert sum(result["historical_weights"].values()) == pytest.approx(1.0, abs=1e-3)
    assert "minimum-volatility" in result["optimization_note"]


def test_rising_market_keeps_max_sharpe_without_note():
    result = _verdict({"AAA": 0.002, "BBB": 0.001, "CCC": -0.0005}, "mvo")
    assert result["optimization_note"] is None
    assert result["historical_weights"]["AAA"] > result["historical_weights"]["CCC"]


def test_black_litterman_uses_equilibrium_prior():
    from quant_brain.mcp import legacy

    frames = {n: _ohlc(i + 1, periods=600, drift=d) for i, (n, d) in enumerate({"AAA": 0.002, "BBB": 0.001}.items())}
    captured = {}
    real = legacy.run_generate_optimized_verdict

    with patch("quant_brain.core.data_loader.resolve_ticker", side_effect=lambda t, period="2y": (frames[t.upper()].copy(), None, t.upper())):
        from pypfopt import BlackLittermanModel

        original = BlackLittermanModel.__init__

        def spy(self, cov_matrix, pi=None, absolute_views=None, **kwargs):
            captured["pi"], captured["views"] = pi, absolute_views
            original(self, cov_matrix, pi=pi, absolute_views=absolute_views, **kwargs)

        with patch.object(BlackLittermanModel, "__init__", spy):
            result = real(["aaa", "bbb"], 10_000, "black_litterman")
    assert "error" not in result
    # Views cover every asset (historical means), not a single "best performer".
    assert set(captured["views"]) == {"AAA", "BBB"}
    # The prior is equilibrium-implied, not the historical means themselves.
    assert not np.allclose(captured["pi"].values, pd.Series(captured["views"]).reindex(captured["pi"].index).values)


# ----------------------------- chart pack -----------------------------


def _chart_pack(tickers, timeframe="2y", drifts=(-0.002, -0.001)):
    import quant_brain.tools.intelligence.plotly_dashboard as dash

    frames = {t.upper(): _ohlc(i + 1, periods=700, drift=d) for i, (t, d) in enumerate(zip(tickers, drifts))}

    def resolve(ticker, period="2y"):
        return frames[ticker.upper()].copy(), None, ticker.upper()

    def fetch(ticker, period="2y", **_):
        return _ohlc(9, periods=700, drift=0.0003), None

    pipeline = {
        "sector_rankings": [{"sector": "IT", "return_pct": 12.3}, {"sector": "Banks", "return_pct": 4.0}],
        "selected_stocks": [{"ticker": "X", "score": 101.0}],
        "confidence": None,
        "data_trace": [{"status": "ok"}, {"status": "failed"}],
    }

    class FakeTicker:
        info = {}
        financials = pd.DataFrame()
        balance_sheet = pd.DataFrame()

    with patch.object(dash, "resolve_ticker", side_effect=resolve), patch(
        "quant_brain.core.data_loader.resolve_ticker", side_effect=resolve
    ), patch.object(dash, "fetch_data", side_effect=fetch), patch(
        "quant_brain.tools.intelligence.engine.fetch_data", side_effect=fetch
    ), patch("quant_brain.tools.intelligence.alpha_engine.fetch_data", side_effect=fetch), patch.object(
        dash, "find_sector_stock_pipeline", return_value=pipeline
    ), patch.object(dash.yf, "Ticker", return_value=FakeTicker()):
        return dash.build_chart_pack(tickers, timeframe=timeframe)


def test_chart_pack_keys_prices_by_resolved_symbol_and_survives_negative_sharpe():
    pack = _chart_pack(["aapl", "msft"])
    assert "error" not in pack
    assert not any("exception" in w or "failed" in w for w in pack["warnings"]), pack["warnings"]
    weights = pack["charts"]["allocation_weights"]
    figure = weights.get("figure", weights)
    assert list(figure["data"][0]["x"]) == ["AAPL", "MSFT"]
    # Negative Sharpe values used to crash the scatter (Plotly rejects negative sizes).
    assert "risk_return_scatter" in pack["charts"]
    # Confidence is None by design; it used to crash every sector chart.
    assert {"sector_relative_strength", "sector_stock_funnel", "confidence_data_trace_panel"} <= set(pack["charts"])


def test_invalid_chart_timeframe_is_clean_error():
    import quant_brain.tools.intelligence.plotly_dashboard as dash

    assert "Invalid timeframe" in dash.build_chart_pack(["AAPL"], timeframe="3y")["error"]


def test_roe_is_computed_per_year_not_repeated():
    import quant_brain.tools.intelligence.plotly_dashboard as dash

    cols = [pd.Timestamp("2025-03-31"), pd.Timestamp("2024-03-31")]
    income = pd.DataFrame({cols[0]: [200.0, 1000.0], cols[1]: [100.0, 900.0]}, index=["Net Income", "Total Revenue"])
    balance = pd.DataFrame({cols[0]: [1000.0], cols[1]: [1000.0]}, index=["Stockholders Equity"])

    class FakeTicker:
        info = {"returnOnEquity": 0.5}
        financials = income
        balance_sheet = balance

    with patch.object(dash.yf, "Ticker", return_value=FakeTicker()):
        data = dash._build_fundamental_series("AAPL")
    assert data["years"] == ["2024", "2025"]
    assert data["roe"] == [pytest.approx(10.0), pytest.approx(20.0)]


# ----------------------------- small fixes -----------------------------


def test_single_strategy_rejects_unknown_indicator():
    from quant_brain.tools.backtesting.single_strategy_bt import run_single_backtest

    with pytest.raises(ValueError, match="Unsupported indicator_type"):
        run_single_backtest(_ohlc(), indicator_type="macd")


def test_stop_basis_reports_min_distance_floor():
    from quant_brain.tools.trading.trade_plan import compute_trade_plan

    # Wide early bars keep ATR large; the last 10 bars are tight, so the swing
    # low sits inside 0.75 ATR and the floor must set the stop.
    idx = pd.bdate_range("2024-01-01", periods=60)
    df = pd.DataFrame({"Open": 100.0, "Close": 100.0, "High": 105.0, "Low": 95.0, "Volume": 1e6}, index=idx)
    df.iloc[-10:, df.columns.get_loc("High")] = 100.01
    df.iloc[-10:, df.columns.get_loc("Low")] = 99.99
    plan = compute_trade_plan(df, "AAPL", equity=100_000)
    assert plan["stop_basis"] == "min_distance"
    assert plan["stop_distance_atr"] == pytest.approx(0.75, abs=0.01)
