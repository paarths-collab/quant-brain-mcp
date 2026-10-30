"""Shared validation and execution conventions for the original strategies."""
import math
import numbers

import numpy as np
import pandas as pd
import vectorbt as vbt

# Also apply the server's 252-session convention for direct strategy calls.
from quant_brain.core.symbols import equity_scope_error
from quant_brain.core import quant_settings  # noqa: F401


def validate(df, minimum, parameters=(), bounds=None):
    for name, value in parameters:
        if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value <= 0:
            return {"error": f"{name} must be a positive integer."}
    if bounds is not None:
        lower, upper = bounds
        if (isinstance(lower, bool) or isinstance(upper, bool) or
                not isinstance(lower, numbers.Real) or not isinstance(upper, numbers.Real) or
                not (0 <= lower < upper <= 100)):
            return {"error": "RSI thresholds must satisfy 0 <= lower < upper <= 100."}
    if not isinstance(df, pd.DataFrame):
        return {"error": "Price history must be a DataFrame with Open, High, Low and Close."}
    refusal = equity_scope_error(df.attrs.get("resolved_ticker") or df.attrs.get("symbol"))
    if refusal:
        return refusal
    if len(df) < minimum:
        return {"error": f"Insufficient history: need at least {minimum} bars including the next execution bar, got {len(df)}."}
    if not df.index.is_monotonic_increasing or not df.index.is_unique:
        return {"error": "Price history index must be unique and in chronological order."}
    for column in ("Open", "High", "Low", "Close"):
        if column not in df or not isinstance(df[column], pd.Series):
            return {"error": f"Price history requires one {column} column."}
        values = pd.to_numeric(df[column], errors="coerce")
        if not pd.api.types.is_numeric_dtype(df[column]):
            return {"error": f"Price history {column} values must be numeric."}
        if not (np.isfinite(values) & (values > 0)).all():
            return {"error": f"Price history contains invalid {column} values; all OHLC prices must be finite and positive."}
    if ((df["High"] < df[["Open", "Close", "Low"]].max(axis=1)) |
            (df["Low"] > df[["Open", "Close", "High"]].min(axis=1))).any():
        return {"error": "Price history has inconsistent OHLC values: High and Low must bound Open and Close."}
    return None


def portfolio(df, entries, exits, **kwargs):
    """Signals observed at the close are filled at the following bar's open."""
    return vbt.Portfolio.from_signals(
        df["Close"].astype(float), entries.shift(1, fill_value=False),
        exits.shift(1, fill_value=False), price=df["Open"].astype(float),
        fees=0.001, freq="1D", **kwargs,
    )


def pct(value):
    return f"{value:.2f}%" if value is not None and math.isfinite(float(value)) else None


def number(value, decimals=2):
    if value is None or not math.isfinite(float(value)):
        return None
    return round(float(value), decimals) if decimals is not None else float(value)


def metadata(initial_cash=100.0):
    return {"signal_timing": "Signals use completed bars and execute at the next bar open; final-bar signals are not executed.",
            "fees": "0.1% per order; no slippage assumed.", "valuation": "Positions marked at each bar close.",
            "initial_cash": initial_cash, "annualization_sessions": 252,
            "position_sizing": "All available simulated cash; fractional units allowed; not a position-size recommendation.",
            "expectancy_unit": "Price-currency units per simulated trade, using the stated initial_cash."}
