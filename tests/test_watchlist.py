"""Tests for scan_watchlist: the weekly-habit tool.

One call over a list of tickers -> per name: last close, distance from key
moving averages, ATR%, 52-week-high distance, volume spike, and which alert
rules fired -- sorted so the most actionable names come first.
"""

import numpy as np
import pandas as pd

from quant_brain.tools.trading.watchlist import scan_frames


def _frame(n=300, start=100.0, drift=0.0005, vol=0.012, seed=1, last_volume_mult=1.0):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(end="2026-08-14", periods=n, freq="B")
    close = pd.Series(start * np.exp(np.cumsum(rng.normal(drift, vol, n))), index=idx)
    volume = pd.Series(1_000_000.0, index=idx)
    volume.iloc[-1] *= last_volume_mult
    return pd.DataFrame(
        {
            "Open": close.shift(1).fillna(close.iloc[0]),
            "High": close * 1.01,
            "Low": close * 0.99,
            "Close": close,
            "Volume": volume,
        }
    )


def test_scan_reports_every_ticker():
    frames = {"AAA": _frame(seed=1), "BBB": _frame(seed=2)}
    result = scan_frames(frames)
    assert {r["ticker"] for r in result["results"]} == {"AAA", "BBB"}


def test_core_fields_present():
    result = scan_frames({"AAA": _frame()})
    row = result["results"][0]
    for key in (
        "ticker", "last_close", "as_of", "day_change_pct",
        "pct_from_20dma", "pct_from_50dma", "pct_from_200dma",
        "atr_pct", "pct_from_52w_high", "volume_vs_20d_avg",
        "rules_fired",
    ):
        assert key in row, f"missing {key}"


def test_volume_spike_rule_fires():
    frames = {"SPIKE": _frame(last_volume_mult=4.0), "QUIET": _frame(seed=5)}
    result = scan_frames(frames)
    by = {r["ticker"]: r for r in result["results"]}
    assert "volume_spike" in by["SPIKE"]["rules_fired"]
    assert "volume_spike" not in by["QUIET"]["rules_fired"]


def test_near_52w_high_rule():
    # Steady strong uptrend ends at/near its high
    frames = {"HIGH": _frame(drift=0.003, vol=0.004, seed=3)}
    result = scan_frames(frames)
    row = result["results"][0]
    assert row["pct_from_52w_high"] > -3.0
    assert "near_52w_high" in row["rules_fired"]


def test_sorted_by_rule_hits_descending():
    frames = {
        "BUSY": _frame(drift=0.003, vol=0.004, seed=3, last_volume_mult=4.0),
        "DEAD": _frame(drift=0.0, vol=0.01, seed=9),
    }
    result = scan_frames(frames)
    hits = [len(r["rules_fired"]) for r in result["results"]]
    assert hits == sorted(hits, reverse=True)


def test_failed_ticker_reported_not_dropped():
    frames = {"GOOD": _frame(), "BAD": pd.DataFrame()}
    result = scan_frames(frames)
    assert {r["ticker"] for r in result["results"]} == {"GOOD"}
    assert result["failed"] == [{"ticker": "BAD", "error": "no data"}] or (
        len(result["failed"]) == 1 and result["failed"][0]["ticker"] == "BAD"
    )


def test_short_history_still_scans_with_available_mas():
    """A ticker with only 60 bars has no 200DMA -- field is None, not a crash."""
    frames = {"YOUNG": _frame(n=60)}
    result = scan_frames(frames)
    row = result["results"][0]
    assert row["pct_from_200dma"] is None
    assert row["pct_from_20dma"] is not None


def _closes(values):
    idx = pd.date_range(end="2026-08-14", periods=len(values), freq="B")
    close = pd.Series(values, index=idx, dtype=float)
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1,
                         "Close": close, "Volume": 1000.0}, index=idx)


def _rules(values):
    return scan_frames({"TEST": _closes(values)})["results"][0]["rules_fired"]


def test_false_crossover_dated_counterexample():
    frame = _closes([1.0] + [100.0] * 198 + [99.75, 101.0])
    assert frame.index[0] == pd.Timestamp("2025-11-07")
    assert frame.index[-1] == pd.Timestamp("2026-08-14")
    assert frame.Close.iloc[-201:-1].mean() == 99.50375
    assert frame.Close.iloc[-200:].mean() == 100.00375
    assert "crossed_above_200dma" not in scan_frames({"TEST": frame})["results"][0]["rules_fired"]


def test_crossovers_and_equality_use_corresponding_averages():
    assert "crossed_above_200dma" in _rules([100] * 199 + [99, 101])
    assert "crossed_below_200dma" in _rules([100] * 199 + [101, 99])
    # The latest close equals its average; equality counts on the upper side.
    assert "crossed_above_200dma" in _rules([100] * 198 + [101, 99, 100])
    # A previous close equal to its average can cross below, but not above.
    assert "crossed_below_200dma" in _rules([100] * 200 + [99])
    assert "crossed_above_200dma" not in _rules([100] * 200 + [101])


def test_crossover_uses_unrounded_values_and_requires_two_averages():
    assert "crossed_above_200dma" in _rules([100] * 199 + [99.999, 100.001])
    assert "crossed_below_200dma" in _rules([100] * 199 + [100.001, 99.999])
    assert not any(rule.startswith("crossed_") for rule in _rules([100] * 199 + [101]))


def test_52_week_high_requires_dated_coverage_and_measures_closes():
    short = scan_frames({"SHORT": _frame(n=60)})["results"][0]
    assert short["pct_from_52w_high"] is None
    assert "near_52w_high" not in short["rules_fired"]
    frame = _closes([100] * 300)
    frame.loc[frame.index[-10], "High"] = 500
    row = scan_frames({"FULL": frame})["results"][0]
    assert row["pct_from_52w_high"] == 0
    assert "near_52w_high" in row["rules_fired"]


def test_52_week_high_rejects_gaps_and_uncovered_window():
    frame = _closes([100] * 300)
    gapped = frame.drop(frame.index[-100:-90])
    for data in (gapped, frame.tail(252)):
        row = scan_frames({"TEST": data})["results"][0]
        assert row["pct_from_52w_high"] is None
        assert "near_52w_high" not in row["rules_fired"]


def test_unsorted_dates_sorted_and_duplicate_dates_rejected():
    frame = _closes([100] * 299 + [105])
    ordered = scan_frames({"TEST": frame})["results"][0]
    shuffled = scan_frames({"TEST": frame.sample(frac=1, random_state=3)})["results"][0]
    assert shuffled == ordered
    duplicate = pd.concat([frame, frame.iloc[[-1]]])
    result = scan_frames({"TEST": duplicate})
    assert not result["results"]
    assert "duplicate" in result["failed"][0]["error"].lower()


def test_52_week_high_rejects_missing_close_and_uses_trailing_window():
    frame = _closes([100] * 300)
    frame.iloc[0, frame.columns.get_loc("Close")] = 500  # outside trailing window
    assert scan_frames({"TEST": frame})["results"][0]["pct_from_52w_high"] == 0
    frame.iloc[-30, frame.columns.get_loc("Close")] = float("nan")
    row = scan_frames({"TEST": frame})["results"][0]
    assert row["pct_from_52w_high"] is None
    assert "near_52w_high" not in row["rules_fired"]


def test_weekly_observations_do_not_establish_daily_coverage():
    idx = pd.date_range(end="2026-08-14", periods=53, freq="7D")
    close = pd.Series(100.0, index=idx)
    frame = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1,
                          "Close": close, "Volume": 1000.0})
    row = scan_frames({"WEEKLY": frame})["results"][0]
    assert row["pct_from_52w_high"] is None
    assert "near_52w_high" not in row["rules_fired"]
    coverage = row["high_52w_coverage"]
    assert coverage["available"] is False and coverage["observations"] == 53
    assert coverage["price_field"] == "supplied Close"
    assert coverage["window_days"] == 364 and coverage["minimum_observations"] == 252
    assert coverage["max_gap_days"] == 7
    full = scan_frames({"DAILY": _closes([100] * 300)})["results"][0]
    assert full["high_52w_coverage"]["available"] is True


def test_display_rounding_does_not_change_predicates():
    from quant_brain.tools.trading.watchlist import _scan_one
    frame = _frame(n=300, last_volume_mult=1.996)
    frame.loc[:, "Close"] = 100.0
    frame.iloc[-1, frame.columns.get_loc("Close")] = 97.996
    row = _scan_one("SYNTH", frame)
    assert row["pct_from_52w_high"] == -2.0
    assert row["volume_vs_20d_avg"] == 2.0
    assert "near_52w_high" not in row["rules_fired"]
    assert "volume_spike" not in row["rules_fired"]
    # Solve the final close for exactly 1.004% above its corresponding 20DMA.
    frame.loc[:, "Close"] = 100.0
    frame.iloc[-1, frame.columns.get_loc("Close")] = 1900 * 1.01004 / (20 - 1.01004)
    row = _scan_one("SYNTH", frame)
    assert row["pct_from_20dma"] == 1.0
    assert "at_20dma" not in row["rules_fired"]


def test_gap_predicate_uses_unrounded_atr_multiple():
    from quant_brain.tools.trading.watchlist import _scan_one
    frame = _frame(n=300)
    for field, value in [('Close', 100.0), ('High', 100.5), ('Low', 99.5), ('Open', 100.0)]:
        frame.loc[:, field] = value
    frame.iloc[-1, frame.columns.get_loc('Open')] = 100.996
    row = _scan_one('SYNTH', frame)
    assert 'gapped_over_1atr' not in row['rules_fired']
    frame.iloc[-1, frame.columns.get_loc('Open')] = 101.004
    assert 'gapped_over_1atr' in _scan_one('SYNTH', frame)['rules_fired']
