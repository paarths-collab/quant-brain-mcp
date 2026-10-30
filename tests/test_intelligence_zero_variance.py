"""A flat benchmark leaves beta undefined; it must not become a confirmed beta of 0.0.

Previously alpha_engine and engine set beta=0.0 when benchmark variance was
<= 0, so the ticker entered the portfolio blend with beta 0.0 and an alpha
equal to its full stock return.
"""

from contextlib import contextmanager
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from quant_brain.mcp.legacy import _compute_portfolio_intelligence, _infer_benchmark_ticker
from quant_brain.tools.intelligence.alpha_engine import calculate_alpha_metrics
from quant_brain.tools.intelligence.engine import get_quant_analysis


def _ohlc(seed, periods=300, vol=0.010, flat=False):
    idx = pd.date_range("2023-01-02", periods=periods, freq="B")
    rng = np.random.default_rng(seed)
    steps = np.zeros(periods) if flat else rng.normal(0.0006, vol, periods)
    close = pd.Series(100.0 * np.exp(np.cumsum(steps)), index=idx)
    return pd.DataFrame(
        {"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close, "Volume": 1_000_000}
    )


@contextmanager
def _benchmarks(by_name):
    def fn(ticker, **kwargs):
        return by_name[ticker], None

    with patch("quant_brain.tools.intelligence.engine.fetch_data", side_effect=fn), patch(
        "quant_brain.tools.intelligence.alpha_engine.fetch_data", side_effect=fn
    ):
        yield


def test_alpha_engine_flat_benchmark_returns_error_dict():
    with _benchmarks({"^GSPC": _ohlc(9, flat=True)}):
        result = calculate_alpha_metrics(_ohlc(1), benchmark_ticker="^GSPC")
    assert "error" in result
    assert "zero variance" in result["error"]
    assert "beta" not in result


def test_quant_engine_flat_benchmark_raises_value_error():
    with _benchmarks({"^GSPC": _ohlc(9, flat=True)}):
        with pytest.raises(ValueError, match="zero variance"):
            get_quant_analysis(_ohlc(1), benchmark_ticker="^GSPC")


def test_normal_benchmark_is_unchanged():
    stock, bench = _ohlc(1), _ohlc(9)
    with _benchmarks({"^GSPC": bench}):
        alpha = calculate_alpha_metrics(stock, benchmark_ticker="^GSPC")
        quant = get_quant_analysis(stock, benchmark_ticker="^GSPC")

    returns = pd.DataFrame({"s": stock["Close"], "b": bench["Close"]}).pct_change(fill_method=None).dropna()
    expected_beta = round(float(np.cov(returns["s"], returns["b"])[0][1] / np.var(returns["b"])), 2)
    assert "error" not in alpha
    assert alpha["beta"] == pytest.approx(expected_beta, abs=0.011)
    assert quant["beta"] == pytest.approx(expected_beta, abs=0.011)
    assert "one_day_var_95" in quant


def test_flat_benchmark_ticker_is_excluded_from_blend_not_given_beta_zero():
    frames = {"AAPL": _ohlc(1), "RELIANCE.NS": _ohlc(2)}
    # RELIANCE.NS is benchmarked against a flat ^NSEI; AAPL has a normal ^GSPC.
    with _benchmarks({"^GSPC": _ohlc(9), "^NSEI": _ohlc(9, flat=True)}):
        per_ticker, blended = _compute_portfolio_intelligence(
            {"AAPL": 0.5, "RELIANCE.NS": 0.5}, frames, _infer_benchmark_ticker
        )

    failed = next(e for e in per_ticker if e["ticker"] == "RELIANCE.NS")
    assert "error" in failed["quant_analysis"]
    assert "error" in failed["alpha_analysis"]
    assert blended["tickers_used"] == ["AAPL"]
    aapl = next(e for e in per_ticker if e["ticker"] == "AAPL")
    assert blended["beta"] == pytest.approx(aapl["alpha_analysis"]["beta"], abs=0.001)
    assert blended["metric_coverage"]["beta"] == ["AAPL"]


def test_only_flat_benchmark_tickers_gives_no_blend():
    with _benchmarks({"^GSPC": _ohlc(9, flat=True)}):
        per_ticker, blended = _compute_portfolio_intelligence(
            {"AAPL": 1.0}, {"AAPL": _ohlc(1)}, _infer_benchmark_ticker
        )
    assert blended is None
    assert len(per_ticker) == 1


# --------------------------- sector pipeline guard ---------------------------


def _run_pipeline(quant_fn, alpha_fn):
    from quant_brain.tools.strategies import sector_pipeline as sp

    intel = {"sector_analytics": [{"sector": "Tech"}], "best_sector": "Tech", "data_trace": []}
    with patch.object(sp, "analyze_sector_intelligence", return_value=intel), patch.object(
        sp, "_pick_universe", return_value={"Tech": {"tickers": ["BAD", "GOOD"]}}
    ), patch.object(sp, "fetch_data", side_effect=lambda t, **kw: (_ohlc(1), None)), patch.object(
        sp, "get_quant_analysis", side_effect=quant_fn
    ), patch.object(sp, "calculate_alpha_metrics", side_effect=alpha_fn):
        return sp.find_sector_stock_pipeline(market="us", top_n_sectors=1, top_n_stocks=2)


def _good_quant(df, benchmark_ticker=None):
    return {"regime": "TRENDING", "beta": 1.1, "sharpe_ratio": 0.8}


def _good_alpha(df, benchmark_ticker=None):
    return {"alpha_annualized_pct": "1.00%", "verdict": "BETA_TRACKER"}


def test_sector_pipeline_skips_ticker_whose_quant_analysis_hits_zero_variance():
    calls = []

    def quant(df, benchmark_ticker=None):
        calls.append(1)
        if len(calls) == 1:  # first universe ticker: BAD
            raise ValueError("Benchmark has zero variance; beta undefined")
        return _good_quant(df, benchmark_ticker)

    result = _run_pipeline(quant, _good_alpha)

    assert [s["ticker"] for s in result["selected_stocks"]] == ["GOOD"]
    failed = [t for t in result["data_trace"] if t["status"] == "failed"]
    assert [(t["ticker"], t["stage"]) for t in failed] == [("BAD", "stock")]
    assert "zero variance" in failed[0]["error"]
    assert any(t["ticker"] == "GOOD" and t["status"] == "ok" for t in result["data_trace"])
    assert result["verdict"] == "MATCHING_HISTORICAL_SCREEN"


def test_sector_pipeline_does_not_surface_fake_alpha_from_error_dict():
    def alpha(df, benchmark_ticker=None):
        return {"error": "Benchmark has zero variance; beta undefined"}

    result = _run_pipeline(_good_quant, alpha)

    # The error dict never becomes a numeric alpha; the pipeline still completes.
    assert len(result["selected_stocks"]) == 2
    assert all(s["alpha"] is None and s["alpha_verdict"] is None for s in result["selected_stocks"])
    assert result["verdict"] == "MATCHING_HISTORICAL_SCREEN"
