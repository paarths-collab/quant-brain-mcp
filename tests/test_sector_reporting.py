"""Synthetic independent checks for the sector screen's reported computations."""
import pandas as pd
import pytest

from quant_brain.tools.strategies import sector_pipeline as sp


def frame(values=range(1, 51), volume=True):
    close = pd.Series(list(values), index=pd.bdate_range("2026-01-01", periods=len(values)), dtype=float)
    data = {"Close": close}
    if volume:
        data["Volume"] = 2.0
    return pd.DataFrame(data)


def test_stock_score_matches_documented_inclusive_high_and_19_interval_formula():
    # Last 20 observations of 1..50 are 31..50. This is 19 return intervals.
    result = sp._stock_score_components(frame())
    assert result == {
        "latest_close_at_20_observation_high": 1.0,
        "close_change_20_observations_pct": pytest.approx(1900 / 31),
        "volume_ratio_10_to_50": 1.0,
    }
    assert sp._score_stock(frame()) == pytest.approx(105 + 1900 / 31)
    # Equality to an earlier close qualifies; the screen does not demand above.
    tied = frame([10] * 50)
    assert sp._score_stock(tied) == 105
    assert sp._score_stock(frame(volume=False)) == pytest.approx(100 + 1900 / 31)


def test_sector_period_high_window_and_unavailable_confidence(monkeypatch):
    monkeypatch.setattr(sp, "_pick_universe", lambda market: {
        "Good": {"index": "GOOD", "tickers": []},
        "Missing": {"index": "MISSING", "tickers": []},
    })
    calls = []
    def fetch(ticker, period):
        calls.append((ticker, period))
        return (frame(), None) if ticker == "GOOD" else (None, "source unavailable")
    monkeypatch.setattr(sp, "fetch_data", fetch)
    result = sp.analyze_sector_intelligence("us", "3m")
    sector = result["sector_analytics"][0]
    assert calls == [("GOOD", "3mo"), ("MISSING", "3mo")]
    assert result["confidence"] is None
    assert "candidate count" in result["confidence_unavailable_reason"]
    assert sector["distance_from_52w_high_pct"] is None
    assert sector["distance_from_period_high_pct"] == 0
    assert sector["return_pct"] == 4900
    assert sector["observed_window"] == {
        "first_observed_date": "2026-01-01T00:00:00",
        "last_observed_date": "2026-03-11T00:00:00",
        "observation_count": 50,
    }
    assert result["coverage"]["configured_sector_count"] == 2
    assert result["coverage"]["successful_sector_count"] == 1
    assert result["data_trace"][1]["error"] == "source unavailable"


def test_pipeline_discloses_actual_window_sample_errors_and_absence_of_strategy_gates(monkeypatch):
    monkeypatch.setattr(sp, "_pick_universe", lambda market: {
        "Tech": {"tickers": ["BEARISH", "MISSING", "OUTSIDE_SAMPLE"]},
    })
    monkeypatch.setattr(sp, "analyze_sector_intelligence", lambda **kw: {
        "sector_analytics": [{"sector": "Tech"}], "data_trace": [],
    })
    calls = []
    def fetch(ticker, period):
        calls.append((ticker, period))
        return (None, "no history") if ticker == "MISSING" else (frame(), None)
    monkeypatch.setattr(sp, "fetch_data", fetch)
    # These values do not gate the score, so a bearish/negative stock stays ranked.
    monkeypatch.setattr(sp, "get_quant_analysis", lambda *a, **kw: {
        "regime": "BEARISH", "sharpe_ratio": -3, "beta": 1,
    })
    monkeypatch.setattr(sp, "calculate_alpha_metrics", lambda *a, **kw: {"error": "alpha unavailable"})
    result = sp.find_sector_stock_pipeline("us", top_n_sectors=1, top_n_stocks=1)
    assert calls == [("BEARISH", "1y"), ("MISSING", "1y")]
    assert result["reproducibility"]["sector_window"] == "1y"
    assert result["reproducibility"]["sampled_tickers_by_sector"] == {"Tech": ["BEARISH", "MISSING"]}
    assert result["confidence"] is None
    stock = result["selected_stocks"][0]
    assert stock["ticker"] == "BEARISH"
    assert stock["score"] == 166.29
    assert stock["breakout_filter"] is None
    assert stock["alpha"] is None
    assert stock["alpha_error"] == "alpha unavailable"
    assert "not selection gates" in stock["scoring_criteria"]
    assert result["strategy"]["name"] == "historical_score_ranking"
    assert [(x["ticker"], x["status"]) for x in result["data_trace"]] == [
        ("BEARISH", "partial"), ("MISSING", "failed"),
    ]


def test_short_or_invalid_history_is_reported_instead_of_ranked(monkeypatch):
    monkeypatch.setattr(sp, "_pick_universe", lambda market: {"Tech": {"tickers": ["SHORT"]}})
    monkeypatch.setattr(sp, "analyze_sector_intelligence", lambda **kw: {
        "sector_analytics": [{"sector": "Tech"}], "data_trace": [],
    })
    monkeypatch.setattr(sp, "fetch_data", lambda *a, **kw: (frame(range(1, 20)), None))
    result = sp.find_sector_stock_pipeline("us", 1, 1)
    assert result["selected_stocks"] == []
    assert "25 finite positive" in result["data_trace"][0]["error"]


def test_ma_label_describes_alignment_instead_of_new_crossover():
    assert sp._moving_average_signal(frame(range(1, 251))["Close"]) == "SHORT_MA_ABOVE_LONG_MA"
