"""Unsupported whole-portfolio inputs never become partial risk on full notional."""
from dataclasses import replace
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from quant_brain.core.portfolio_risk import calculate_portfolio_risk
from quant_brain.mcp.legacy import _compute_portfolio_intelligence, run_generate_optimized_verdict
from tests.test_portfolio_intelligence import calculate, history


def test_missing_held_history_never_renormalizes_the_surviving_weight():
    result = calculate({"A": .6, "B": .4}, {"A": history([.01] * 80)})
    assert result["status"] == "unavailable"
    assert result["metrics"] is None
    assert result["weights"] == {"A": .6, "B": .4}
    assert "Missing held histories: B" in result["reason"]


@pytest.mark.parametrize("weights", [{"A": .5}, {"A": -.1, "B": 1.1}, {"A": float("nan")},
                                     {"A": float("inf")}, {"A": True}, {}])
def test_invalid_or_incomplete_weights_are_unavailable(weights):
    result = calculate(weights, {"A": history([.01] * 80)})
    assert result["status"] == "unavailable"
    assert result["metrics"] is None


def test_zero_weight_asset_can_be_omitted_with_disclosure():
    result = calculate({"A": 1., "B": 0}, {"A": history([.01] * 60)})
    assert result["status"] == "available"
    assert result["excluded_zero_weight_assets"] == ["B"]


@pytest.mark.parametrize("currency", [None, "INR"])
def test_unknown_or_mixed_observed_currency_is_unavailable(currency):
    result = calculate({"A": .5, "B": .5}, {"A": history([.01] * 60), "B": history([.01] * 60, currency)})
    assert result["status"] == "unavailable"
    assert result["metrics"] is None
    assert "currency" in result["reason"]


def test_notional_currency_is_required_even_with_us_or_nse_symbols():
    result = calculate_portfolio_risk({"A.NS": 1}, {"A.NS": history([.01] * 60)},
                                     notional=1000, notional_currency=None)
    assert result["status"] == "unavailable"
    assert "suffixes are not currency evidence" in result["reason"]


def test_insufficient_overlap_and_single_asset_sample_minimum():
    a = history([.01] * 60)
    shifted = replace(a, closes=a.closes.set_axis(a.closes.index + pd.Timedelta(days=365)))
    for weights, frames in [({"A": 1}, {"A": history([.01] * 59)}),
                            ({"A": .5, "B": .5}, {"A": a, "B": shifted})]:
        result = calculate(weights, frames)
        assert result["status"] == "unavailable"
        assert "Insufficient aligned returns" in result["reason"]


@pytest.mark.parametrize("bad", [None, float("nan"), float("inf"), 0., -10., True])
def test_missing_or_invalid_closes_never_fill(bad):
    frame = history([.01] * 80)
    close = frame.closes.astype(object).copy()
    close.iloc[20] = bad
    result = calculate({"A": 1}, {"A": replace(frame, closes=close)})
    assert result["status"] == "unavailable"
    assert result["metrics"] is None


def test_duplicate_dates_and_missing_adjustment_metadata_are_unavailable():
    base = history([.01] * 60)
    duplicate = replace(base, closes=pd.concat([base.closes, base.closes.iloc[:1]]))
    for invalid in [duplicate, replace(base, adjustment_policy=""), replace(base, source="")]:
        assert calculate({"A": 1}, {"A": invalid})["status"] == "unavailable"


def test_adjustment_conventions_must_match():
    base = history([.01] * 60)
    result = calculate({"A": .5, "B": .5}, {"A": base, "B": replace(base, adjustment_policy="other")})
    assert result["status"] == "unavailable"
    assert "adjustment" in result["reason"]


def test_legacy_never_fetches_guessed_benchmarks_or_blends_constituents():
    with patch("quant_brain.tools.intelligence.engine.get_quant_analysis", side_effect=AssertionError("must not call")), \
         patch("quant_brain.tools.intelligence.alpha_engine.calculate_alpha_metrics", side_effect=AssertionError("must not call")):
        entries, result = _compute_portfolio_intelligence({"A": .5, "B.NS": .5}, {})
    assert entries == []
    assert result["status"] == "unavailable"
    assert result["metrics"] is None
    assert "Legacy inputs" in result["reason"]


def test_legacy_preserves_holdout_but_risk_and_regression_remain_explicitly_unavailable():
    close = pd.Series(100 * np.exp(np.cumsum(np.random.default_rng(2).normal(.001, .01, 300))),
                      index=pd.bdate_range("2023-01-01", periods=300))
    with patch("quant_brain.core.data_loader.resolve_ticker", return_value=(pd.DataFrame({"Close": close}), None, "A")), \
         patch("quant_brain.tools.optimization.mean_variance.run_mvo_basic", return_value={"weights": {"A": 1}}):
        result = run_generate_optimized_verdict(["A"], 10000)
    assert "error" not in result
    assert result["final_verdict"] == result["backtest_verdict"]
    assert result["validation"]["method"] == "chronological_holdout"
    risk = result["risk_assessment"]
    assert risk["status"] == "unavailable"
    assert risk["one_day_var_95_amount"] is risk["one_day_var_95_pct"] is risk["var_coverage"] is None
    assert risk["capital_plan"] == "UNDETERMINED_RISK_UNAVAILABLE"
    assert result["portfolio_intelligence"]["blended"] is None
    assert result["alpha_analysis"] is None
    assert result["factor_exposure"] == "UNKNOWN"
    assert "blended across" not in result["reasoning"]
    assert "no capital-at-risk figure" in result["reasoning"]


UNAVAILABLE_PLAN = "UNDETERMINED_RISK_UNAVAILABLE"


def _ohlc(seed, periods=300, start=100.0, drift=0.0006, vol=0.010):
    idx = pd.date_range("2023-01-02", periods=periods, freq="B")
    rng = np.random.default_rng(seed)
    close = pd.Series(start * np.exp(np.cumsum(rng.normal(drift, vol, periods))), index=idx)
    return pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1_000_000}
    )


def test_chart_pack_does_not_plot_fake_zero_var_when_risk_unavailable():
    from quant_brain.tools.intelligence import plotly_dashboard as dash

    idx = pd.date_range("2023-01-02", periods=300, freq="B")
    price_df = pd.DataFrame(
        {"AAA": _ohlc(1)["Close"].values, "BBB": _ohlc(2)["Close"].values}, index=idx
    )
    verdict = {
        "backtest_metrics": {
            "portfolio_total_return": "5.00%",
            "portfolio_sharpe": 0.9,
            "portfolio_drawdown": "-3.00%",
        },
        "risk_assessment": {
            "status": "unavailable",
            "reason": "portfolio intelligence failed for 2 of 2 held ticker(s)",
            "one_day_var_95_pct": None,
            "one_day_var_95_amount": None,
            "capital_plan": UNAVAILABLE_PLAN,
            "risk_flags": [],
        },
        "historical_weights": {"AAA": 0.5, "BBB": 0.5},
    }
    with patch.object(dash, "_prepare_price_frame", return_value=(price_df, {}, [])), patch.object(
        dash, "run_generate_optimized_verdict", return_value=verdict
    ), patch.object(dash, "_build_fundamental_series", side_effect=RuntimeError("offline")), patch.object(
        dash, "find_sector_stock_pipeline", return_value={}
    ):
        pack = dash.build_chart_pack(["AAA", "BBB"])

    assert pack["status"] == "ok"
    bars = pack["charts"]["optimization_comparison_bars"]
    assert "VaR 95%" not in [trace.get("name") for trace in bars["data"]]
    annotations = bars["layout"].get("annotations", [])
    assert any("VaR 95% unavailable" in a.get("text", "") for a in annotations)
    assert "risk_return_scatter" in pack["charts"]


def test_chart_pack_handles_mixed_none_and_float_var():
    from quant_brain.tools.intelligence import plotly_dashboard as dash

    idx = pd.date_range("2023-01-02", periods=300, freq="B")
    price_df = pd.DataFrame({"AAA": _ohlc(1)["Close"].values, "BBB": _ohlc(2)["Close"].values}, index=idx)

    def verdict(var):
        return {
            "backtest_metrics": {
                "portfolio_total_return": "5.00%",
                "portfolio_sharpe": 0.9,
                "portfolio_drawdown": "-3.00%",
            },
            "risk_assessment": {"one_day_var_95_pct": var},
            "historical_weights": {"AAA": 0.5, "BBB": 0.5},
        }

    def fake_verdict(tickers, amount, optimize_type, **_):
        return verdict(None if optimize_type == "mvo" else "-2.10%")

    with patch.object(dash, "_prepare_price_frame", return_value=(price_df, {}, [])), patch.object(
        dash, "run_generate_optimized_verdict", side_effect=fake_verdict
    ), patch.object(dash, "_build_fundamental_series", side_effect=RuntimeError("offline")), patch.object(
        dash, "find_sector_stock_pipeline", return_value={}
    ):
        pack = dash.build_chart_pack(["AAA", "BBB"])

    bars = pack["charts"]["optimization_comparison_bars"]
    var_trace = next(t for t in bars["data"] if t.get("name") == "VaR 95%")
    y = var_trace["y"]
    if isinstance(y, dict):  # plotly may emit a typed-array {"dtype", "bdata"} payload
        import base64

        y = np.frombuffer(base64.b64decode(y["bdata"]), dtype=y["dtype"]).tolist()
    assert y[0] is None or np.isnan(y[0])  # the unavailable method is a gap, not a 0 bar
    assert -2.1 in y
    assert not bars["layout"].get("annotations")


@pytest.mark.parametrize("field,value", [("price_basis", "unadjusted_close"), ("interval", "1wk")])
def test_unadjusted_or_non_daily_prices_are_unavailable(field, value):
    base = history([.01] * 80)
    result = calculate({"A": 1}, {"A": replace(base, **{field: value})})
    assert result["status"] == "unavailable"
    assert "Source-adjusted daily" in result["reason"]
