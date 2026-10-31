"""Evidence-bound, constant-weight daily portfolio risk (method v1).

This pure calculator does not fetch data, infer currencies, fill prices, or fit weights.
"""
from dataclasses import dataclass
import math
from typing import Mapping

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class PortfolioHistory:
    """Source-adjusted daily closes, indexed by local trading date.

    Metadata describes actual source observations, never a symbol-based guess.
    ``adjustment_policy`` identifies compatible source adjustment semantics.
    """

    closes: pd.Series
    currency: str | None
    source: str
    adjustment_policy: str
    calendar: str
    timezone: str
    price_field: str = "Close"
    price_basis: str = "provider_adjusted_daily_close"
    interval: str = "1d"


def _intervals(history: PortfolioHistory):
    if not isinstance(history, PortfolioHistory):
        raise ValueError("History must include source-adjustment and currency metadata")
    if not all(isinstance(v, str) and v.strip() for v in (
        history.source, history.adjustment_policy, history.calendar, history.timezone, history.price_field
    )):
        raise ValueError("Missing source/date/adjustment metadata")
    if not isinstance(history.closes, pd.Series) or not isinstance(history.closes.index, pd.DatetimeIndex):
        raise ValueError("Closes must be a dated daily Series")
    if history.price_basis != "provider_adjusted_daily_close" or history.interval != "1d":
        raise ValueError("Source-adjusted daily close basis and 1d interval are required")
    prices = history.closes.copy()
    if prices.index.hasnans:
        raise ValueError("Missing observation date")
    # Preserve local trading dates; converting to UTC can change their dates.
    dates = prices.index.tz_localize(None).normalize()
    if dates.has_duplicates:
        raise ValueError("Duplicate trading dates")
    prices.index = dates
    prices = prices.sort_index()
    if len(prices) < 2:
        raise ValueError("Insufficient price observations")
    if any(isinstance(v, (bool, np.bool_)) for v in prices):
        raise ValueError("Closes must be finite and positive")
    try:
        values = prices.to_numpy(dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError("Closes must be finite and positive") from exc
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("Missing, nonfinite or nonpositive closes; no filling is permitted")
    pairs = pd.MultiIndex.from_arrays([prices.index[:-1], prices.index[1:]], names=["start", "end"])
    returns = values[1:] / values[:-1] - 1
    if not np.isfinite(returns).all():
        raise ValueError("Nonfinite source returns")
    return pd.Series(returns, index=pairs), {
        "currency": history.currency, "source": history.source,
        "adjustment_policy": history.adjustment_policy, "calendar": history.calendar,
        "timezone": history.timezone, "price_field": history.price_field,
        "price_basis": history.price_basis, "interval": history.interval,
        "first_date": prices.index[0].date().isoformat(), "last_date": prices.index[-1].date().isoformat(),
        "price_observations": len(prices), "return_observations": len(returns),
    }


def calculate_portfolio_risk(
    weights: Mapping[str, float], histories: Mapping[str, PortfolioHistory], *,
    notional: float, notional_currency: str | None,
    benchmark: PortfolioHistory | None = None,
) -> dict:
    """Compute risk on complete held weights; unsupported inputs return explicit limits.

    Benchmark regression may use a smaller intersected interval sample. Portfolio-only
    diagnostics always retain their own sample. All numerical outputs are unrounded.
    """
    result = {
        "method_version": "portfolio_risk_v1", "status": "unavailable", "reason": None,
        "weights": dict(weights), "currency": notional_currency, "notional": notional,
        "minimum_aligned_returns": 60, "sample": None, "histories": {},
        "excluded_zero_weight_assets": [], "metrics": None,
        "benchmark": {"status": "unavailable", "reason": "No explicit benchmark supplied",
                      "beta": None, "alpha_annualized": None, "r_squared": None},
        "assumptions": [
            "Constant original weights, rebalanced daily; not buy-and-hold.",
            "No fees, slippage, taxes or currency conversion.",
            "Sample volatility annualized with 252 trading days; empirical 5% linear quantile.",
            "At least 60 aligned returns is a sample minimum, not a precision guarantee.",
        ],
        "limitations": ["Consecutive source observations aligned by both start and end dates; no forward fill. Exchange-session completeness is not certified."],
    }
    try:
        if not weights:
            raise ValueError("Complete held weights are required")
        parsed = {}
        for asset, raw in weights.items():
            if isinstance(raw, (bool, np.bool_)):
                raise ValueError("Weights must be finite and nonnegative")
            value = float(raw)
            if not math.isfinite(value) or value < 0:
                raise ValueError("Weights must be finite and nonnegative")
            parsed[asset] = value
        if abs(math.fsum(parsed.values()) - 1) > 1e-8:
            raise ValueError("Complete weights must sum to one within 1e-8; no renormalization")
        if isinstance(notional, (bool, np.bool_)) or not math.isfinite(float(notional)) or float(notional) <= 0:
            raise ValueError("Notional must be finite and positive")
        if (not isinstance(notional_currency, str) or len(notional_currency) != 3
                or not notional_currency.isalpha() or notional_currency != notional_currency.upper()
                or notional_currency in {"XXX", "NAN"}):
            raise ValueError("Observed notional currency is required; symbol suffixes are not currency evidence")
        held = sorted(asset for asset, weight in parsed.items() if weight > 0)
        result["excluded_zero_weight_assets"] = sorted(asset for asset, weight in parsed.items() if weight == 0)
        missing = [asset for asset in held if asset not in histories]
        if missing:
            raise ValueError(f"Missing held histories: {', '.join(missing)}; whole-portfolio risk unavailable")
        series = {}
        for asset in held:
            history = histories[asset]
            if not isinstance(history, PortfolioHistory) or history.currency != notional_currency:
                raise ValueError(f"Unknown or mixed observed currency for {asset}; no FX conversion")
            series[asset], result["histories"][asset] = _intervals(history)
        policies = {histories[asset].adjustment_policy for asset in held}
        if len(policies) != 1:
            raise ValueError("Incompatible adjustment conventions")
        aligned = pd.concat(series, axis=1, join="inner").sort_index()
        count = len(aligned)
        result["sample"] = {
            "aligned_returns": count,
            "excluded_intervals": {asset: len(series[asset]) - count for asset in held},
            "date_pairs": [[a.date().isoformat(), b.date().isoformat()] for a, b in aligned.index],
            "start_date": aligned.index[0][0].date().isoformat() if count else None,
            "end_date": aligned.index[-1][1].date().isoformat() if count else None,
        }
        if count < 60:
            raise ValueError(f"Insufficient aligned returns: {count}; at least 60 required")
        portfolio = aligned.mul(pd.Series(parsed).reindex(held)).sum(axis=1)
        values = portfolio.to_numpy()
        quantile = float(np.quantile(values, .05, method="linear"))
        es = float(values[values <= quantile].mean())
        wealth = np.concatenate(([1.], np.cumprod(1 + values)))
        if not np.isfinite(wealth).all():
            raise ValueError("Portfolio wealth overflow")
        result["metrics"] = {
            "one_day_var_95_return": quantile, "expected_shortfall_95_return": es,
            "one_day_var_95_loss": max(0., -quantile) * float(notional),
            "expected_shortfall_95_loss": max(0., -es) * float(notional),
            "annualized_volatility": float(values.std(ddof=1) * math.sqrt(252)),
            "max_drawdown": float(np.min(wealth / np.maximum.accumulate(wealth) - 1)),
            "terminal_wealth": float(wealth[-1]), "returns": values.tolist(),
        }
        result["status"] = "available"
    except (TypeError, ValueError, OverflowError) as exc:
        result["reason"] = str(exc)
        return result

    if benchmark is not None:
        regression = result["benchmark"]
        try:
            if benchmark.currency != notional_currency:
                raise ValueError("Benchmark observed currency must match the portfolio")
            if benchmark.adjustment_policy not in policies:
                raise ValueError("Benchmark adjustment convention must match the portfolio")
            if any(benchmark.calendar != histories[asset].calendar for asset in held):
                raise ValueError("Benchmark calendar must match the holdings")
            benchmark_returns, metadata = _intervals(benchmark)
            joint = pd.concat([portfolio.rename("portfolio"), benchmark_returns.rename("benchmark")], axis=1, join="inner").sort_index()
            regression.update({"history": metadata, "aligned_returns": len(joint),
                               "date_pairs": [[a.date().isoformat(), b.date().isoformat()] for a, b in joint.index]})
            if len(joint) < 60:
                raise ValueError("Benchmark requires at least 60 matching return intervals")
            x, y = joint["benchmark"].to_numpy(), joint["portfolio"].to_numpy()
            # Price-derived constant returns can differ by a few floating-point ulps.
            if np.ptp(x) <= 16 * np.finfo(float).eps:
                raise ValueError("Zero benchmark variance; regression unavailable")
            beta = float(np.cov(y, x, ddof=1)[0, 1] / np.var(x, ddof=1))
            regression.update({"status": "available", "reason": None, "beta": beta,
                               "alpha_annualized": float(252 * (y.mean() - beta * x.mean()))})
            if np.ptp(y) <= 16 * np.finfo(float).eps:
                regression["r_squared_reason"] = "Constant portfolio returns; correlation undefined"
            else:
                regression["r_squared"] = float(np.corrcoef(y, x)[0, 1] ** 2)
        except (TypeError, ValueError, AttributeError) as exc:
            regression["reason"] = str(exc)
    return result
