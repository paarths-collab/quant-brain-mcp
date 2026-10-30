"""Missing portfolio risk must never be reported as zero risk.

Defect: when no held ticker produced intelligence (`blended is None`),
`run_generate_optimized_verdict` fell back to `one_day_var_pct = 0.0`, so
capital-at-risk became 0.00, the capital plan became LUMP_SUM_ACCEPTABLE, the
tail-risk flag was silently skipped and `factor_exposure` defaulted to
SYSTEMATIC_BETA. Per-ticker, a missing metric was also turned into 0.0 before
blending (`default=0.0` / `.get(..., 0.0)`).

Fix: unavailable risk is None end to end (`status="unavailable"`, null VaR,
capital_plan "UNDETERMINED_RISK_UNAVAILABLE", explicit flag, factor_exposure
"UNKNOWN"); each blended metric is averaged only over the tickers that report
it, and a confirmed 0.0 stays 0.0.
"""

import re
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from quant_brain.mcp.legacy import _compute_portfolio_intelligence, _infer_benchmark_ticker, run_generate_optimized_verdict

UNAVAILABLE_PLAN = "UNDETERMINED_RISK_UNAVAILABLE"


def _ohlc(seed, periods=300, start=100.0, drift=0.0006, vol=0.010):
    idx = pd.date_range("2023-01-02", periods=periods, freq="B")
    rng = np.random.default_rng(seed)
    close = pd.Series(start * np.exp(np.cumsum(rng.normal(drift, vol, periods))), index=idx)
    return pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1_000_000}
    )


def _stub(seed_by_ticker, **kwargs):
    def _fn(ticker, period="2y", interval="1d"):
        if ticker in seed_by_ticker:
            return _ohlc(seed_by_ticker[ticker], **kwargs)
        return {"error": f"No data found for ticker '{ticker}'."}

    return _fn


def _run(stub, tickers=("GOODCO",), amount=10000, method="min_volatility"):
    with patch("quant_brain.core.data_loader.fetch_stock_data", side_effect=stub):
        return run_generate_optimized_verdict(list(tickers), amount, method)


def _blended(var="-1.50", **overrides):
    base = {
        "one_day_var_95_pct": None if var is None else float(var),
        "beta": 1.0,
        "alpha_annualized": 0.01,
        "r_squared": 0.5,
        "dominant_regime": "TRENDING",
        "coverage_weight": 1.0,
        "tickers_used": ["GOODCO"],
        "metric_coverage": {},
    }
    base.update(overrides)
    return base


def _run_with_intel(per_ticker, blended, amount=10000):
    stub = _stub({"GOODCO": 1})
    with patch("quant_brain.mcp.legacy._compute_portfolio_intelligence", return_value=(per_ticker, blended)):
        return _run(stub, amount=amount)


def _entry(ticker="GOODCO"):
    return {"ticker": ticker, "weight": 1.0, "benchmark": "^GSPC", "quant_analysis": {}, "alpha_analysis": {}}


def _assert_unavailable(result, factor_exposure="UNKNOWN"):
    risk = result["risk_assessment"]
    assert risk["status"] == "unavailable"
    assert risk["reason"]
    assert risk["one_day_var_95_pct"] is None
    assert risk["one_day_var_95_amount"] is None
    assert risk["capital_plan"] == UNAVAILABLE_PLAN
    assert any(f.startswith("Risk analysis unavailable") for f in risk["risk_flags"])
    assert not any("Tail risk" in f for f in risk["risk_flags"])
    assert result["factor_exposure"] == factor_exposure

    reasoning = result["reasoning"]
    assert "LUMP_SUM_ACCEPTABLE" not in reasoning
    assert "SIP_PREFERRED" not in reasoning
    assert "Capital plan:" not in reasoning
    assert "capital-at-risk on notional" not in reasoning
    # No standalone "0.00" figure (e.g. "10.00%" in a return is fine).
    assert not re.search(r"(?<![\d.])0\.00(?!\d)", reasoning)
    assert "Risk analysis was unavailable" in reasoning
    assert "no capital-at-risk figure or capital plan was derived" in reasoning


# --------------------------- (a) every ticker's intelligence fails ---------------------------


def test_all_intelligence_failing_reports_unavailable_not_zero_risk():
    # Benchmark ^GSPC has no data, so every held ticker's alpha/quant analysis errors out.
    result = _run(_stub({"GOODCO": 1}))

    assert "error" not in result
    assert result["portfolio_intelligence"]["blended"] is None
    _assert_unavailable(result)
    assert "failed for 1 of 1 held ticker" in result["risk_assessment"]["reason"]


def test_missing_risk_does_not_change_the_holdout_verdict():
    with_risk = _run(_stub({"GOODCO": 1, "^GSPC": 2}))
    without_risk = _run(_stub({"GOODCO": 1}))

    assert with_risk["risk_assessment"]["status"] == "available"
    assert without_risk["risk_assessment"]["status"] == "unavailable"
    assert without_risk["backtest_metrics"] == with_risk["backtest_metrics"]
    assert without_risk["final_verdict"] == without_risk["backtest_verdict"] == with_risk["final_verdict"]


def test_unavailable_risk_keeps_backward_compatible_keys():
    risk = _run(_stub({"GOODCO": 1}))["risk_assessment"]
    assert {"one_day_var_95_pct", "one_day_var_95_amount", "capital_plan", "risk_flags"} <= set(risk)


# --------------------------- (b) patched ([], None) shortcut ---------------------------


def test_empty_intelligence_shortcut_is_unavailable_too():
    result = _run_with_intel([], None)

    _assert_unavailable(result)
    assert "0 tickers analyzed" in result["risk_assessment"]["reason"]
    assert result["final_verdict"] == result["backtest_verdict"]


def test_blended_without_any_var_is_unavailable_even_if_beta_is_present():
    result = _run_with_intel([_entry()], _blended(var=None))

    # Alpha is present here, so factor exposure is still derivable; only risk is unavailable.
    _assert_unavailable(result, factor_exposure="SYSTEMATIC_BETA")
    assert "not reported" in result["risk_assessment"]["reason"]


def test_alpha_unavailable_gives_unknown_factor_exposure_with_available_var():
    result = _run_with_intel([_entry()], _blended(var="-1.50", alpha_annualized=None))

    assert result["risk_assessment"]["status"] == "available"
    assert result["factor_exposure"] == "UNKNOWN"
    assert "Alpha=unavailable" in result["reasoning"]


# --------------------------- (c) per-metric blending ---------------------------


def _fake_analyses(quant_by_ticker, alpha_by_ticker):
    return (
        patch(
            "quant_brain.tools.intelligence.engine.get_quant_analysis",
            side_effect=lambda df, benchmark_ticker=None: quant_by_ticker[df.attrs["name"]],
        ),
        patch(
            "quant_brain.tools.intelligence.alpha_engine.calculate_alpha_metrics",
            side_effect=lambda df, benchmark_ticker=None: alpha_by_ticker[df.attrs["name"]],
        ),
    )


def _named_frames(*names):
    frames = {}
    for name in names:
        df = _ohlc(1)
        df.attrs["name"] = name
        frames[name] = df
    return frames


def _blend_fake(weights, quant, alpha):
    p_quant, p_alpha = _fake_analyses(quant, alpha)
    with p_quant, p_alpha:
        return _compute_portfolio_intelligence(weights, _named_frames(*weights), _infer_benchmark_ticker)


def test_ticker_missing_var_is_excluded_from_var_blend_not_counted_as_zero():
    quant = {"AAA": {"regime": "TRENDING"}, "BBB": {"one_day_var_95": "-2.00%", "regime": "TRENDING"}}
    alpha = {
        "AAA": {"beta": 1.0, "alpha_annualized": 0.0, "r_squared": 0.5},
        "BBB": {"beta": 2.0, "alpha_annualized": 0.0, "r_squared": 0.5},
    }
    _, blended = _blend_fake({"AAA": 0.6, "BBB": 0.4}, quant, alpha)

    # Old behaviour: 0.6 * 0.0 + 0.4 * -2.0 = -0.8 (missing VaR diluted to zero).
    assert blended["one_day_var_95_pct"] == -2.0
    assert blended["metric_coverage"]["one_day_var_95_pct"] == ["BBB"]
    assert blended["metric_coverage"]["beta"] == ["AAA", "BBB"]
    assert blended["beta"] == pytest.approx(0.6 * 1.0 + 0.4 * 2.0)
    assert blended["tickers_used"] == ["AAA", "BBB"]


def test_unparseable_and_missing_alpha_metrics_are_none_not_zero():
    quant = {
        "AAA": {"one_day_var_95": "garbage", "regime": "TRENDING"},
        "BBB": {"one_day_var_95": "-1.00%", "regime": "TRENDING"},
    }
    alpha = {
        "AAA": {"beta": None, "alpha_annualized": float("nan"), "r_squared": 0.8},
        "BBB": {"beta": 1.2, "alpha_annualized": 0.10, "r_squared": 0.4},
    }
    _, blended = _blend_fake({"AAA": 0.5, "BBB": 0.5}, quant, alpha)

    assert blended["one_day_var_95_pct"] == -1.0
    assert blended["beta"] == 1.2
    assert blended["alpha_annualized"] == 0.1
    assert blended["r_squared"] == pytest.approx(0.6)
    assert blended["metric_coverage"] == {
        "one_day_var_95_pct": ["BBB"],
        "beta": ["BBB"],
        "alpha_annualized": ["BBB"],
        "r_squared": ["AAA", "BBB"],
    }


def test_metric_missing_everywhere_blends_to_none():
    quant = {"AAA": {"regime": "TRENDING"}, "BBB": {"regime": "TRENDING"}}
    alpha = {"AAA": {"beta": 1.0}, "BBB": {"beta": 1.0}}
    _, blended = _blend_fake({"AAA": 0.5, "BBB": 0.5}, quant, alpha)

    assert blended is not None
    assert blended["one_day_var_95_pct"] is None
    assert blended["alpha_annualized"] is None
    assert blended["r_squared"] is None
    assert blended["metric_coverage"]["one_day_var_95_pct"] == []


# --------------------------- (d) available path unchanged ---------------------------


def test_available_path_reports_available_with_unchanged_semantics():
    result = _run(_stub({"GOODCO": 1, "^GSPC": 2}))

    risk = result["risk_assessment"]
    blended = result["portfolio_intelligence"]["blended"]
    assert risk["status"] == "available"
    assert risk["reason"] is None
    assert risk["one_day_var_95_pct"] == f"{blended['one_day_var_95_pct']:.2f}%"
    assert risk["one_day_var_95_amount"] == round(abs(blended["one_day_var_95_pct"]) / 100 * 10000, 2)
    assert risk["capital_plan"] == "NOT_PROVIDED_RESEARCH_ONLY"
    assert result["factor_exposure"] in {"SYSTEMATIC_BETA", "IDIOSYNCRATIC_ALPHA"}
    assert "No capital deployment recommendation" in result["reasoning"]
    assert not any(f.startswith("Risk analysis unavailable") for f in risk["risk_flags"])
    assert set(blended["metric_coverage"]) == {"one_day_var_95_pct", "beta", "alpha_annualized", "r_squared"}
    assert blended["metric_coverage"]["one_day_var_95_pct"] == blended["tickers_used"]


def test_small_notional_high_var_does_not_generate_capital_advice():
    result = _run_with_intel([_entry()], _blended(var="-4.00"), amount=1000)

    risk = result["risk_assessment"]
    assert risk["status"] == "available"
    assert risk["one_day_var_95_pct"] == "-4.00%"
    assert risk["one_day_var_95_amount"] == 40.0
    assert risk["capital_plan"] == "NOT_PROVIDED_RESEARCH_ONLY"
    assert any("Tail risk elevated" in f for f in risk["risk_flags"])
    assert "No capital deployment recommendation" in result["reasoning"]


def test_large_notional_or_low_var_does_not_generate_capital_advice():
    large = _run_with_intel([_entry()], _blended(var="-4.00"), amount=10000)
    low = _run_with_intel([_entry()], _blended(var="-1.00"), amount=1000)

    assert large["risk_assessment"]["capital_plan"] == "NOT_PROVIDED_RESEARCH_ONLY"
    assert low["risk_assessment"]["capital_plan"] == "NOT_PROVIDED_RESEARCH_ONLY"


# --------------------------- (e) a confirmed zero stays zero ---------------------------


def test_confirmed_zero_var_is_blended_as_zero_and_counted():
    quant = {
        "AAA": {"one_day_var_95": "0.00%", "regime": "TRENDING"},
        "BBB": {"one_day_var_95": "-2.00%", "regime": "TRENDING"},
    }
    alpha = {t: {"beta": 0.0, "alpha_annualized": 0.0, "r_squared": 0.0} for t in ("AAA", "BBB")}
    _, blended = _blend_fake({"AAA": 0.5, "BBB": 0.5}, quant, alpha)

    assert blended["one_day_var_95_pct"] == -1.0
    assert blended["metric_coverage"]["one_day_var_95_pct"] == ["AAA", "BBB"]
    assert blended["beta"] == 0.0
    assert blended["alpha_annualized"] == 0.0
    assert blended["r_squared"] == 0.0
    assert blended["metric_coverage"]["beta"] == ["AAA", "BBB"]


def test_genuine_zero_var_stays_zero_without_capital_advice():
    result = _run_with_intel([_entry()], _blended(var="0.0", alpha_annualized=0.0))

    risk = result["risk_assessment"]
    assert risk["status"] == "available"
    assert risk["reason"] is None
    assert risk["one_day_var_95_pct"] == "0.00%"
    assert risk["one_day_var_95_amount"] == 0.0
    assert risk["capital_plan"] == "NOT_PROVIDED_RESEARCH_ONLY"
    assert result["factor_exposure"] == "SYSTEMATIC_BETA"
    assert "capital-at-risk on notional 10000 is 0.00" in result["reasoning"]


# --------------------------- (f) dashboard tolerates unavailable risk ---------------------------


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


# --------------------------- partial coverage, coercion, serialization ---------------------------


def test_partial_var_coverage_is_surfaced_through_the_full_verdict():
    quant = {"AAA": {"regime": "TRENDING"}, "BBB": {"one_day_var_95": "-2.00%", "regime": "TRENDING"}}
    alpha = {t: {"beta": 1.0, "alpha_annualized": 0.0, "r_squared": 0.5} for t in ("AAA", "BBB")}
    p_quant, p_alpha = _fake_analyses(quant, alpha)
    frames = _named_frames("AAA", "BBB")
    frames["AAA"].attrs["name"] = "AAA"
    with p_quant, p_alpha, patch(
        "quant_brain.mcp.legacy._compute_portfolio_intelligence",
        side_effect=lambda w, f, b: _compute_portfolio_intelligence({"AAA": 0.6, "BBB": 0.4}, frames, b),
    ):
        result = _run(_stub({"GOODCO": 1}))

    risk = result["risk_assessment"]
    assert risk["status"] == "available"
    assert risk["var_coverage"] == {
        "tickers_used": ["BBB"],
        "tickers_analyzed": ["AAA", "BBB"],
        "weight_share": 0.4,
    }
    assert "VaR covers only ['BBB'] of the analyzed ['AAA', 'BBB']" in result["reasoning"]


def test_full_var_coverage_has_no_partial_note():
    quant = {t: {"one_day_var_95": "-1.00%", "regime": "TRENDING"} for t in ("AAA", "BBB")}
    alpha = {t: {"beta": 1.0, "alpha_annualized": 0.0, "r_squared": 0.5} for t in ("AAA", "BBB")}
    p_quant, p_alpha = _fake_analyses(quant, alpha)
    frames = _named_frames("AAA", "BBB")
    with p_quant, p_alpha, patch(
        "quant_brain.mcp.legacy._compute_portfolio_intelligence",
        side_effect=lambda w, f, b: _compute_portfolio_intelligence({"AAA": 0.6, "BBB": 0.4}, frames, b),
    ):
        result = _run(_stub({"GOODCO": 1}))

    coverage = result["risk_assessment"]["var_coverage"]
    assert coverage["weight_share"] == 1.0
    assert coverage["tickers_used"] == coverage["tickers_analyzed"]
    assert "VaR covers only" not in result["reasoning"]


def test_var_coverage_is_null_when_unavailable():
    assert _run_with_intel([], None)["risk_assessment"]["var_coverage"] is None


def test_flag_for_missing_var_does_not_claim_intelligence_was_not_computed():
    result = _run_with_intel([_entry()], _blended(var=None))
    flag = next(f for f in result["risk_assessment"]["risk_flags"] if f.startswith("Risk analysis unavailable"))
    assert "could not be computed" not in flag
    assert "not reported" in flag


def test_string_betas_are_coerced_or_dropped_never_zeroed():
    quant = {t: {"one_day_var_95": "-1.00%", "regime": "TRENDING"} for t in ("AAA", "BBB")}
    alpha = {
        "AAA": {"beta": "1.2", "alpha_annualized": 0.0, "r_squared": 0.5},
        "BBB": {"beta": "12.5%", "alpha_annualized": 0.0, "r_squared": 0.5},
    }
    _, blended = _blend_fake({"AAA": 0.5, "BBB": 0.5}, quant, alpha)

    assert blended["beta"] == 1.2
    assert blended["metric_coverage"]["beta"] == ["AAA"]


def test_unavailable_risk_never_prefers_sip_for_small_amounts():
    result = _run_with_intel([], None, amount=1000)

    assert result["risk_assessment"]["capital_plan"] == UNAVAILABLE_PLAN
    assert "SIP_PREFERRED" not in result["reasoning"]


@pytest.mark.parametrize("available", [True, False])
def test_result_is_strict_json_serializable(available):
    import json

    from quant_brain.utils.serializer import serialize_output

    result = _run_with_intel([_entry()], _blended(var="-1.50") if available else None)

    assert result["risk_assessment"]["status"] == ("available" if available else "unavailable")
    json.dumps(serialize_output(result), allow_nan=False)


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

    def fake_verdict(tickers, amount, optimize_type):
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
