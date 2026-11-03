"""Historical swing/ATR risk arithmetic.

The public MCP interface uses compute_risk_scenario, which supplies no share
count, price targets or order instructions. compute_trade_plan is retained as
an internal simulation calculator for existing Python callers.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

SWING_LOOKBACK = 10       # bars for the structural swing low/high
ATR_LENGTH = 14
ATR_STOP_MULT = 2.0       # fallback stop distance in ATRs
MIN_STOP_ATR = 0.75       # a stop closer than this is inside daily noise
MAX_RISK_PCT = 50.0
MIN_HISTORY_BARS = 40


def _currency_for(ticker: str) -> tuple[str, str]:
    if str(ticker).upper().endswith((".NS", ".BO")):
        return "INR", "₹"
    return "USD", "$"


def _atr(df: pd.DataFrame, length: int = ATR_LENGTH) -> pd.Series:
    high, low, close = df["High"], df["Low"], df["Close"]
    prev_close = close.shift(1)
    true_range = pd.concat(
        [high - low, (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    return true_range.ewm(alpha=1 / length, min_periods=length, adjust=False).mean()


def compute_trade_plan(
    df: pd.DataFrame,
    ticker: str,
    equity: float,
    risk_pct: float = 1.0,
    direction: str = "long",
    *, _include_sizing: bool = True,
) -> dict:
    """Build a sized trade plan from daily OHLC history.

    The stop is the tighter of (a) the recent swing low/high and (b) a
    2*ATR stop -- but never closer than 0.75*ATR to the entry, so normal
    daily noise cannot knock the position out immediately.
    Position size = risk budget / stop distance, capped so the position
    value never exceeds equity (no implicit leverage).
    """
    direction = str(direction).strip().lower()
    if direction not in {"long", "short"}:
        return {"error": f"Invalid direction '{direction}'. Use 'long' or 'short'."}
    try:
        equity = float(equity)
        risk_pct = float(risk_pct)
    except (TypeError, ValueError):
        return {"error": "equity and risk_pct must be numbers."}
    if not math.isfinite(equity) or equity <= 0:
        return {"error": "equity must be finite and positive."}
    if not (0 < risk_pct <= MAX_RISK_PCT):
        return {"error": f"risk_pct must be between 0 and {MAX_RISK_PCT} (percent of equity risked)."}

    if df is None or df.empty or len(df) < MIN_HISTORY_BARS:
        return {
            "error": (
                f"Insufficient history for a trade plan: need at least {MIN_HISTORY_BARS} "
                f"daily bars, got {0 if df is None else len(df)}."
            )
        }

    required = ["Open", "High", "Low", "Close", "Volume"]
    if any(column not in df.columns for column in required):
        return {"error": "History must include Open, High, Low, Close and Volume."}
    try:
        values = df[required].to_numpy(dtype=float)
    except (TypeError, ValueError):
        return {"error": "History must contain numeric OHLCV values."}
    if not np.isfinite(values).all() or (values[:, :4] <= 0).any() or (values[:, 4] < 0).any():
        return {"error": "History must contain finite, positive prices and nonnegative volume."}
    df = pd.DataFrame(values, index=df.index, columns=required)
    if (df["High"] < df["Low"]).any():
        return {"error": "History contains inconsistent OHLC price ranges."}
    if not df.index.is_monotonic_increasing or not df.index.is_unique:
        return {"error": "History must have unique chronological observations."}

    close = float(df["Close"].iloc[-1])
    atr_series = _atr(df)
    atr = float(atr_series.iloc[-1])
    if not math.isfinite(atr) or atr <= 0:
        return {"error": "ATR is undefined for this history (flat or invalid data)."}

    entry = close  # reference entry at last close; a live order would refine this

    if direction == "long":
        swing_stop = float(df["Low"].tail(SWING_LOOKBACK).min())
        atr_stop = entry - ATR_STOP_MULT * atr
        # tighter = the HIGHER of the two (closer to entry), but outside noise
        stop = max(swing_stop, atr_stop)
        stop = min(stop, entry - MIN_STOP_ATR * atr)
        stop_distance = entry - stop
    else:
        swing_stop = float(df["High"].tail(SWING_LOOKBACK).max())
        atr_stop = entry + ATR_STOP_MULT * atr
        stop = min(swing_stop, atr_stop)
        stop = max(stop, entry + MIN_STOP_ATR * atr)
        stop_distance = stop - entry

    if stop_distance <= 0 or not math.isfinite(stop_distance):
        return {"error": "Could not derive a valid stop distance from this history."}

    if stop == swing_stop:
        stop_basis = "swing"
    elif stop == atr_stop:
        stop_basis = "atr"
    else:
        # Both candidates sat inside daily noise; the minimum-distance floor set the stop.
        stop_basis = "min_distance"
    # Size using the exact prices shown to the user, so rounding cannot increase
    # the displayed maximum loss past the requested risk budget.
    entry, stop = round(entry, 2), round(stop, 2)
    stop_distance = round(abs(entry - stop), 2)
    if entry <= 0 or stop <= 0 or stop_distance <= 0:
        return {"error": "Entry and stop must remain positive and distinct at price precision."}
    risk_amount = equity * (risk_pct / 100.0)
    if not _include_sizing:
        currency, _symbol = _currency_for(ticker)
        return {
            "ticker": str(ticker).upper(), "user_scenario_direction": direction,
            "as_of": str(df.index[-1].date()) if hasattr(df.index[-1], "date") else str(df.index[-1]),
            "currency": currency, "reference_close": entry,
            "historical_reference_level": stop, "reference_method": stop_basis,
            "distance_per_unit": stop_distance, "distance_in_atr": round(stop_distance / atr, 2),
            "atr_14": round(atr, 2), "user_notional": equity,
            "user_risk_pct": risk_pct, "user_risk_budget": round(risk_amount, 2),
            "avg_daily_turnover_20d": round(float((df["Close"] * df["Volume"]).tail(20).mean()), 0),
            "assessment_type": "Historical risk scenario, not a trade instruction or position-size recommendation.",
            "limitations": [
                "Reference levels describe the supplied historical swing/ATR rule; they are not entry, exit or target prices.",
                "The user supplies direction, notional and risk percentage; no shares or allocation are recommended.",
                "Daily data may be delayed. Gaps, slippage and fees are not modeled by the distance calculation.",
            ],
        }
    risk_shares = risk_amount / stop_distance
    affordable_shares = equity / entry
    if not math.isfinite(risk_shares) or not math.isfinite(affordable_shares):
        return {"error": "Position sizing exceeds supported numeric precision."}
    shares = math.floor(risk_shares)

    note = None
    size_capped_by_equity = False
    max_affordable = math.floor(affordable_shares)
    if shares > max_affordable:
        shares = max_affordable
        size_capped_by_equity = True
        note = (
            "Position size capped by equity (no leverage assumed); actual risk is "
            "below the requested risk_pct."
        )

    currency, symbol = _currency_for(ticker)

    if shares <= 0:
        return {
            "error": (
                f"Cannot size this trade: one share at {symbol}{entry:,.2f} with a "
                f"{symbol}{stop_distance:,.2f} stop distance exceeds the "
                f"{symbol}{risk_amount:,.2f} risk budget ({risk_pct}% of equity). "
                "No integer-share simulation fits these user-supplied constraints."
            ),
            "ticker": str(ticker).upper(),
            "entry": round(entry, 2),
            "stop": round(stop, 2),
            "stop_distance": round(stop_distance, 2),
            "risk_budget": round(risk_amount, 2),
        }

    sign = 1 if direction == "long" else -1
    targets = {
        f"{k}R": round(entry + sign * k * stop_distance, 2) for k in (1, 2, 3)
    }

    turnover_20d = float((df["Close"] * df["Volume"]).tail(20).mean())
    order_value = shares * entry
    order_pct = (order_value / turnover_20d * 100) if turnover_20d > 0 else None

    side_word = "below" if direction == "long" else "above"
    plan = {
        "ticker": str(ticker).upper(),
        "direction": direction,
        "as_of": str(df.index[-1].date()) if hasattr(df.index[-1], "date") else str(df.index[-1]),
        "currency": currency,
        "entry": round(entry, 2),
        "stop": round(stop, 2),
        "stop_basis": stop_basis,
        "stop_distance": stop_distance,
        "stop_distance_atr": round(stop_distance / atr, 2),
        "atr_14": round(atr, 2),
        "shares": shares,
        "position_value": round(order_value, 2),
        "position_pct_of_equity": round(order_value / equity * 100, 1),
        "max_loss": round(shares * stop_distance, 2),
        "risk_budget": round(risk_amount, 2),
        "targets": targets,
        "invalidation": (
            f"Historical reference is {side_word} {symbol}{round(stop, 2)}; this is a scenario boundary, not an exit instruction."
        ),
        "liquidity": {
            "avg_daily_turnover_20d": round(turnover_20d, 0),
            "order_value": round(order_value, 2),
            "order_pct_of_daily_turnover": round(order_pct, 3) if order_pct is not None else None,
            "note": "Orders above ~1% of daily turnover may move the price." if order_pct and order_pct > 1 else None,
        },
        "size_capped_by_equity": size_capped_by_equity,
        "note": note,
        "disclaimer": (
            "Educational analysis from delayed end-of-day data, not investment advice. "
            "Entry references the last close; the calculation does not recommend an order."
        ),
    }
    return plan


def compute_risk_scenario(df: pd.DataFrame, ticker: str, equity: float, risk_pct: float = 1.0, direction: str = "long") -> dict:
    """Public historical risk arithmetic, without automatic sizing or targets."""
    return compute_trade_plan(df, ticker, equity, risk_pct, direction, _include_sizing=False)
