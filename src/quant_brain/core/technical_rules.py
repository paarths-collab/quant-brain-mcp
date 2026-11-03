"""Deterministic technical indicators for user rules.

Each indicator is computed from a resolved listing's daily price history
(Yahoo, adjusted for splits/dividends; requires QUANT_YFINANCE_ENABLED=1) cut at
the evaluation date. The price symbol comes only from the stored listing
(`provider_symbols.yahoo`), never from a guessed suffix. Missing data makes a
rule unknown, never a pass. Values can change if the provider revises history;
every result names the symbol, the last session used and the number of sessions.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd

from quant_brain.core.financial_facts import InsufficientEvidence

TRADING_DAYS = 252

# name: (parameters with (min, max, default), unit, description)
INDICATORS = {
    "rsi": ({"length": (2, 100, 14)}, "index 0-100", "Relative Strength Index (Wilder)"),
    "price_vs_sma": ({"length": (5, 400, 200)}, "percent", "Close vs its simple moving average, % above (+) or below (-)"),
    "price_vs_ema": ({"length": (5, 400, 50)}, "percent", "Close vs its exponential moving average, %"),
    "sma_fast_vs_slow": ({"fast": (5, 200, 50), "slow": (10, 400, 200)}, "percent",
                         "Fast SMA vs slow SMA, % (positive = fast above slow, e.g. golden cross)"),
    "return_pct": ({"sessions": (1, 756, 63)}, "percent", "Price change over the last N sessions, %"),
    "volatility_pct": ({"sessions": (10, 756, 63)}, "percent", "Annualized volatility of daily returns over N sessions, %"),
    "drawdown_from_high_pct": ({"sessions": (20, 756, 252)}, "percent", "Close vs highest close over N sessions, % (0 = at the high)"),
    "macd_histogram": ({"fast": (2, 100, 12), "slow": (3, 200, 26), "signal": (2, 100, 9)}, "price units",
                       "MACD line minus its signal line (positive = bullish momentum)"),
    "adx": ({"length": (2, 100, 14)}, "index 0-100", "Average Directional Index (trend strength)"),
}


def normalize_params(indicator: str, params) -> dict:
    if indicator not in INDICATORS:
        raise ValueError(f"unsupported indicator {indicator!r}; use one of {', '.join(sorted(INDICATORS))}")
    spec = INDICATORS[indicator][0]
    params = {} if params is None else params
    if not isinstance(params, dict) or set(params) - set(spec):
        raise ValueError(f"{indicator} accepts only these params: {', '.join(spec) or 'none'}")
    out = {}
    for name, (low, high, default) in spec.items():
        value = params.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{indicator}.{name} must be an integer from {low} to {high}")
        out[name] = value
    if "fast" in out and "slow" in out and out["fast"] >= out["slow"]:
        raise ValueError(f"{indicator}: fast must be shorter than slow")
    return out


def sessions_needed(indicator: str, params: dict) -> int:
    """Minimum daily sessions for a stable value (warm-up included)."""
    if indicator in ("rsi", "adx"):
        return params["length"] * 5
    if indicator == "price_vs_ema":
        return params["length"] * 3
    if indicator == "macd_histogram":
        return (params["slow"] + params["signal"]) * 3
    if indicator == "sma_fast_vs_slow":
        return params["slow"]
    if indicator in ("return_pct",):
        return params["sessions"] + 1
    if indicator in ("volatility_pct", "drawdown_from_high_pct"):
        return params["sessions"]
    return params["length"]


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def compute(frame: pd.DataFrame, indicator: str, params: dict) -> float:
    close = frame["Close"].astype(float)
    if indicator == "rsi":
        delta = close.diff()
        gain = delta.clip(lower=0).ewm(alpha=1 / params["length"], adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1 / params["length"], adjust=False).mean()
        if loss.iloc[-1] == 0:
            return 100.0
        return float(100 - 100 / (1 + gain.iloc[-1] / loss.iloc[-1]))
    if indicator == "price_vs_sma":
        return float((close.iloc[-1] / close.tail(params["length"]).mean() - 1) * 100)
    if indicator == "price_vs_ema":
        return float((close.iloc[-1] / _ema(close, params["length"]).iloc[-1] - 1) * 100)
    if indicator == "sma_fast_vs_slow":
        return float((close.tail(params["fast"]).mean() / close.tail(params["slow"]).mean() - 1) * 100)
    if indicator == "return_pct":
        return float((close.iloc[-1] / close.iloc[-1 - params["sessions"]] - 1) * 100)
    if indicator == "volatility_pct":
        returns = close.pct_change().dropna().tail(params["sessions"])
        return float(returns.std(ddof=1) * np.sqrt(TRADING_DAYS) * 100)
    if indicator == "drawdown_from_high_pct":
        return float((close.iloc[-1] / close.tail(params["sessions"]).max() - 1) * 100)
    if indicator == "macd_histogram":
        line = _ema(close, params["fast"]) - _ema(close, params["slow"])
        return float((line - _ema(line, params["signal"])).iloc[-1])
    if indicator == "adx":
        import pandas_ta as ta
        result = ta.adx(frame["High"].astype(float), frame["Low"].astype(float), close, length=params["length"])
        column = next((c for c in (result.columns if result is not None else []) if c.startswith("ADX_")), None)
        value = result[column].dropna().iloc[-1] if column else None
        if value is None or not np.isfinite(value):
            raise InsufficientEvidence("ADX could not be computed from this history")
        return float(value)
    raise ValueError("unknown indicator")


class PriceHistory:
    """Fetch each listing's history once per evaluation, cut at the evaluation date."""

    def __init__(self, listings, owner, fetch=None):
        self.listings, self.owner, self.fetch = listings, owner, fetch
        self.cache: dict[str, tuple] = {}

    def _symbol(self, entity_id: str) -> tuple[str, str]:
        market = "NSE" if entity_id.startswith("IN:") else "US"
        found = [x for x in self.listings.search(self.owner, market, entity_id, limit=100)["listings"]
                 if x["entity_id"] == entity_id and (x.get("provider_symbols") or {}).get("yahoo")]
        symbols = {x["provider_symbols"]["yahoo"] for x in found}
        if len(symbols) != 1:
            raise InsufficientEvidence(
                "no single price symbol is mapped for this company; resolve its listing with "
                f"{market.lower()}_resolve_company (refresh=True) so the price feed is confirmed")
        return symbols.pop(), found[0]["listing_id"]

    def frame(self, entity_id: str, as_of: date, sessions: int) -> tuple[pd.DataFrame, dict]:
        key = entity_id
        if key not in self.cache:
            try:
                symbol, listing_id = self._symbol(entity_id)
                if self.fetch is None:
                    from quant_brain.core.optional_yahoo import require_enabled
                    from quant_brain.core.data_loader import fetch_stock_data
                    require_enabled()
                    data = fetch_stock_data(symbol, period="5y")
                else:
                    data = self.fetch(symbol)
                if isinstance(data, dict) or data is None or data.empty or "Close" not in data:
                    raise InsufficientEvidence("price history is unavailable from the provider")
                data = data.copy()
                data.index = pd.to_datetime(data.index).tz_localize(None) if getattr(data.index, "tz", None) else pd.to_datetime(data.index)
                self.cache[key] = (data.sort_index(), {"provider": "yahoo", "symbol": symbol, "listing_id": listing_id,
                                                       "adjustment": "provider split/dividend adjusted"})
            except Exception as exc:  # cache the failure so every rule reports the same reason
                self.cache[key] = (None, {"error": str(exc)[:300] if isinstance(exc, (InsufficientEvidence, ValueError)) else
                                          "price history is unavailable (enable QUANT_YFINANCE_ENABLED=1 and resolve the listing)"})
        data, meta = self.cache[key]
        if data is None:
            raise InsufficientEvidence(meta["error"])
        cut = data[data.index.date <= as_of].dropna(subset=["Close"])
        if len(cut) < sessions:
            raise InsufficientEvidence(f"needs {sessions} daily sessions up to {as_of}; only {len(cut)} available")
        return cut, {**meta, "last_session": cut.index[-1].date().isoformat(), "sessions_available": len(cut)}


def evaluate_rule(history: PriceHistory, entity_id: str, rule: dict, as_of: date) -> dict:
    row = {"id": rule["id"], "indicator": rule["indicator"], "params": rule["params"], "operator": rule["operator"],
           "threshold": rule["threshold"], "unit": INDICATORS[rule["indicator"]][1], "status": "unknown",
           "value": None, "reason": None, "evidence": None}
    try:
        needed = sessions_needed(rule["indicator"], rule["params"])
        frame, evidence = history.frame(entity_id, as_of, needed)
        value = compute(frame, rule["indicator"], rule["params"])
        if not np.isfinite(value):
            raise InsufficientEvidence("indicator value is undefined for this history")
        rounded = Decimal(repr(value)).quantize(Decimal("0.0001"))
        threshold = Decimal(rule["threshold"])
        row.update(value=format(rounded, "f"), evidence={**evidence, "sessions_needed": needed},
                   status="pass" if (rounded >= threshold if rule["operator"] == "gte" else rounded <= threshold) else "fail")
    except InsufficientEvidence as exc:
        row["reason"] = str(exc)
    return row
