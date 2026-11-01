"""Watchlist scanner: one call, every name's actionable state.

The weekly-habit tool: a trader runs this over their list every Sunday and
sees which names actually did something -- crossed a moving average, spiked
volume, approached a 52-week high, gapped -- sorted most-actionable first.
"""

from __future__ import annotations

import math

import pandas as pd

MIN_BARS = 25
NEAR_HIGH_PCT = -2.0        # within 2% of the 52w high
VOLUME_SPIKE_MULT = 2.0     # last volume > 2x its 20d average
GAP_ATR_MULT = 1.0          # open gapped more than 1 ATR from prior close


def _pct_from(close: float, level: float | None) -> float | None:
    if level is None or not math.isfinite(level) or level == 0:
        return None
    return (close / level - 1) * 100


def _last_ma(close: pd.Series, length: int) -> float | None:
    if len(close) < length:
        return None
    value = float(close.rolling(length).mean().iloc[-1])
    return value if math.isfinite(value) else None


def _high_52w(close: pd.Series) -> float | None:
    """Highest closing price in the trailing 364 calendar days, if covered.

    This conservative heuristic accepts at most seven calendar days from the
    window start to its first observation or between observations, with at least
    252 valid daily closes, allowing
    ordinary weekends and short holidays without treating count alone as dated coverage. It is
    not an exchange calendar: longer closures and missing/non-finite closes
    make the high unavailable. The end is the latest supplied observation.
    """
    if not isinstance(close.index, pd.DatetimeIndex) or close.index.hasnans:
        return None
    start = close.index[-1] - pd.Timedelta(days=364)
    year = close.loc[close.index >= start]
    if len(year) < 252 or year.index[0] - start > pd.Timedelta(days=7):
        return None
    if (year.index.to_series().diff().dropna() > pd.Timedelta(days=7)).any():
        return None
    if not all(math.isfinite(float(value)) for value in year):
        return None
    return float(year.max())


def _atr_pct(df: pd.DataFrame, length: int = 14) -> float | None:
    if len(df) < length + 1:
        return None
    high, low, close = df["High"], df["Low"], df["Close"]
    prev_close = close.shift(1)
    tr = pd.concat([high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    atr = float(tr.ewm(alpha=1 / length, min_periods=length, adjust=False).mean().iloc[-1])
    last = float(close.iloc[-1])
    if not math.isfinite(atr) or last == 0:
        return None
    return atr / last * 100


def _scan_one(ticker: str, df: pd.DataFrame) -> dict:
    close = df["Close"].astype(float)
    last = float(close.iloc[-1])
    prev = float(close.iloc[-2])
    as_of = df.index[-1]

    ma20 = _last_ma(close, 20)
    ma50 = _last_ma(close, 50)
    ma200 = _last_ma(close, 200)

    high_52w = _high_52w(close)

    vol = df["Volume"].astype(float)
    vol_avg_20 = float(vol.tail(21).iloc[:-1].mean()) if len(vol) > 21 else float(vol.mean())
    vol_ratio = float(vol.iloc[-1]) / vol_avg_20 if vol_avg_20 > 0 else None

    atr_pct = _atr_pct(df)
    open_last = float(df["Open"].iloc[-1])
    gap_pct = round((open_last / prev - 1) * 100, 2) if prev else None
    gap_in_atr = (
        abs(open_last - prev) / (atr_pct / 100 * last)
        if atr_pct and last
        else None
    )

    row = {
        "ticker": ticker,
        "as_of": str(as_of.date()) if hasattr(as_of, "date") else str(as_of),
        "last_close": round(last, 2),
        "day_change_pct": round((last / prev - 1) * 100, 2) if prev else None,
        "gap_pct": gap_pct,
        "pct_from_20dma": _pct_from(last, ma20),
        "pct_from_50dma": _pct_from(last, ma50),
        "pct_from_200dma": _pct_from(last, ma200),
        "pct_from_52w_high": _pct_from(last, high_52w),
        "high_52w_coverage": {
            "price_field": "supplied Close", "window_days": 364, "minimum_observations": 252,
            "max_gap_days": 7, "available": high_52w is not None,
            "observations": int((close.index >= close.index[-1] - pd.Timedelta(days=364)).sum()) if isinstance(close.index, pd.DatetimeIndex) else 0,
            "note": "Conservative daily-observation heuristic, not an exchange-calendar completeness guarantee",
        },
        "atr_pct": atr_pct,
        "volume_vs_20d_avg": vol_ratio,
    }

    rules: list[str] = []
    if row["pct_from_52w_high"] is not None and row["pct_from_52w_high"] >= NEAR_HIGH_PCT:
        rules.append("near_52w_high")
    if vol_ratio is not None and vol_ratio >= VOLUME_SPIKE_MULT:
        rules.append("volume_spike")
    prev_ma200 = _last_ma(close.iloc[:-1], 200)
    if prev_ma200 is not None and ma200 is not None:
        if prev < prev_ma200 and last >= ma200:
            rules.append("crossed_above_200dma")
        elif prev >= prev_ma200 and last < ma200:
            rules.append("crossed_below_200dma")
    if row["pct_from_20dma"] is not None and abs(row["pct_from_20dma"]) <= 1.0:
        rules.append("at_20dma")
    if gap_in_atr is not None and gap_in_atr >= GAP_ATR_MULT:
        rules.append("gapped_over_1atr")

    for field in ("pct_from_20dma", "pct_from_50dma", "pct_from_200dma", "pct_from_52w_high", "atr_pct", "volume_vs_20d_avg"):
        if row[field] is not None:
            row[field] = round(row[field], 2)
    row["rules_fired"] = rules
    return row


def scan_frames(frames: dict[str, pd.DataFrame]) -> dict:
    """Scan pre-fetched OHLC frames. Pure function; fetching happens upstream."""
    results = []
    failed = []
    for ticker, df in frames.items():
        if df is None or df.empty or len(df) < MIN_BARS or "Close" not in getattr(df, "columns", []):
            failed.append({"ticker": ticker, "error": "no data"})
            continue
        try:
            if df.index.has_duplicates:
                raise ValueError("duplicate observation dates")
            df = df.sort_index()
            if isinstance(df.index, pd.DatetimeIndex):
                if df.index.hasnans:
                    raise ValueError("missing observation dates")
                if df.index.normalize().has_duplicates:
                    raise ValueError("duplicate observation dates")
            results.append(_scan_one(ticker, df))
        except Exception as exc:
            failed.append({"ticker": ticker, "error": str(exc)})

    results.sort(key=lambda r: len(r["rules_fired"]), reverse=True)
    return {
        "results": results,
        "failed": failed,
        "rules_checked": [
            "near_52w_high", "volume_spike", "crossed_above_200dma",
            "crossed_below_200dma", "at_20dma", "gapped_over_1atr",
        ],
    }


def scan_watchlist(tickers: list[str], period: str = "1y") -> dict:
    """Fetch each ticker (with .NS resolution) and scan. Entry point for MCP."""
    from quant_brain.core.data_loader import resolve_ticker

    frames: dict[str, pd.DataFrame] = {}
    failed: list[dict] = []
    seen: set[str] = set()
    for raw in tickers:
        df, err, resolved = resolve_ticker(str(raw), period=period)
        if resolved in seen:
            continue
        seen.add(resolved)
        if err or df is None or df.empty:
            failed.append({"ticker": resolved, "error": err or "no data", **({"error_type": err.error_type} if getattr(err, "error_type", None) else {})})
        else:
            frames[resolved] = df

    out = scan_frames(frames)
    out["failed"] = failed + out["failed"]
    out["period"] = period
    out["disclaimer"] = "End-of-day data (delayed); not investment advice."
    return out
