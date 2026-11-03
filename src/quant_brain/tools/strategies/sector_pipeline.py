from __future__ import annotations

from typing import Any
import numpy as np
import pandas as pd

from quant_brain.core.data_loader import VALID_PERIODS, fetch_data
from quant_brain.core.sector_data import INDIAN_SECTORS, US_SECTORS
from quant_brain.tools.intelligence.alpha_engine import calculate_alpha_metrics
from quant_brain.tools.intelligence.engine import get_quant_analysis


_STOCK_SCORE_DESCRIPTION = (
    "100 if latest close equals the maximum of the last 20 closes (including latest), "
    "plus percent close change over the last 20 observations (19 intervals), "
    "plus 5 times mean last-10 volume / max(mean last-50 volume, 1). "
    "Regime, alpha, beta and Sharpe are informational; they are not selection gates."
)
_CONFIDENCE_UNAVAILABLE = "No calibrated confidence estimate is implemented; candidate count is coverage only."


def _observed_window(close: pd.Series) -> dict[str, Any]:
    return {
        "first_observed_date": close.index[0].isoformat(),
        "last_observed_date": close.index[-1].isoformat(),
        "observation_count": len(close),
    }


def _usable_close(frame) -> pd.Series:
    if "Close" not in frame:
        return pd.Series(dtype=float)
    close = pd.to_numeric(frame["Close"], errors="coerce")
    close = close.where(np.isfinite(close) & (close > 0)).dropna()
    # Duplicate observations cannot supply independent history.
    return close[~close.index.duplicated(keep="last")].sort_index()



# Shorthand accepted in addition to every period the data loader supports.
# Every alias must map to a supported period.
_TIMEFRAME_ALIASES = {
    "1m": "1mo",
    "3m": "3mo",
    "6m": "6mo",
    "1yr": "1y",
    "12m": "1y",
    "24m": "2y",
    "60m": "5y",
    "120m": "10y",
}


def _normalize_timeframe(timeframe: str | None, default: str = "1y") -> str:
    """Map a timeframe to a supported period; reject anything else.

    Unknown values used to fall back silently to the default, so inputs such as
    "6mo" or "ytd" were analysed as one year without notice.
    """
    raw = (timeframe or "").strip().lower()
    if not raw:
        return default
    if raw in VALID_PERIODS:
        return raw
    if raw in _TIMEFRAME_ALIASES:
        return _TIMEFRAME_ALIASES[raw]
    accepted = sorted(VALID_PERIODS | set(_TIMEFRAME_ALIASES))
    raise ValueError(f"Unsupported timeframe '{timeframe}'. Use one of: {', '.join(accepted)}.")


def _pick_universe(market: str) -> dict[str, dict[str, Any]]:
    market_key = market.strip().lower()
    if market_key in {"india", "in", "nse"}:
        return INDIAN_SECTORS
    if market_key in {"us", "usa", "nyse", "nasdaq"}:
        return US_SECTORS
    raise ValueError("market must be one of: india, us")


def _score_sector(index_df) -> float:
    if index_df is None or index_df.empty:
        return float("-inf")
    start = float(index_df["Close"].iloc[0])
    end = float(index_df["Close"].iloc[-1])
    return ((end / start) - 1) * 100 if start else float("-inf")


def _max_drawdown_pct(close: pd.Series) -> float:
    rolling_peak = close.cummax()
    drawdown = (close / rolling_peak) - 1.0
    return float(drawdown.min() * 100)


def _moving_average_signal(close: pd.Series, short_window: int = 50, long_window: int = 200) -> str:
    if len(close) < long_window:
        return "INSUFFICIENT_DATA"
    sma_short = close.rolling(short_window).mean().iloc[-1]
    sma_long = close.rolling(long_window).mean().iloc[-1]
    if pd.isna(sma_short) or pd.isna(sma_long):
        return "INSUFFICIENT_DATA"
    return "SHORT_MA_ABOVE_LONG_MA" if float(sma_short) > float(sma_long) else "SHORT_MA_AT_OR_BELOW_LONG_MA"


SCORE_WEIGHTS = {"risk_adjusted": 0.50, "momentum": 0.35, "drawdown": 0.15}


def _zscores(values: list[float]) -> list[float]:
    """Standardize to mean 0 / std 1. Returns zeros when there is no spread."""
    if not values:
        return []
    arr = np.asarray(values, dtype=float)
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    std = float(arr.std())
    if std < 1e-12:
        return [0.0] * len(values)
    return ((arr - float(arr.mean())) / std).tolist()


def _apply_composite_scores(analytics: list[dict[str, Any]]) -> None:
    """Compute each sector's composite score from z-scored components, in place.

    Every term is standardized across the sector cross-section before weighting.
    Without this, raw units dominate: momentum runs on the order of +/-40 (percent)
    while risk_adjusted is roughly +/-2, so the 0.50 weight on risk_adjusted was
    swamped regardless of intent.

    Momentum is the period return. It was previously `-dist_from_high`, which is
    non-negative by construction and therefore *rewarded* sectors for trading
    further below their 52-week high -- inverting the intended signal.
    """
    if not analytics:
        return

    z_risk = _zscores([item["_risk_adjusted_raw"] for item in analytics])
    z_momentum = _zscores([item["_momentum_raw"] for item in analytics])
    z_drawdown = _zscores([item["_drawdown_raw"] for item in analytics])

    for item, zr, zm, zd in zip(analytics, z_risk, z_momentum, z_drawdown):
        score = (
            SCORE_WEIGHTS["risk_adjusted"] * zr
            + SCORE_WEIGHTS["momentum"] * zm
            - SCORE_WEIGHTS["drawdown"] * zd
        )
        item["composite_score"] = round(score, 3)
        item["score_components"] = {
            "risk_adjusted_z": round(zr, 3),
            "momentum_z": round(zm, 3),
            "drawdown_z": round(zd, 3),
        }
        for key in ("_risk_adjusted_raw", "_momentum_raw", "_drawdown_raw"):
            item.pop(key, None)


# A sector index feed more than this many calendar days behind the freshest
# fetched index is flagged stale rather than silently stamped "ok". Live audit
# found 5 of 8 Indian sector indices stuck 28 days behind the other 3, with
# every row stamped "status": "ok" and no way to tell them apart -- rankings
# silently compared mismatched windows.
STALE_AFTER_DAYS = 5


def analyze_sector_intelligence(market: str = "india", timeframe: str = "1y") -> dict[str, Any]:
    """Compute sector return, risk, momentum, drawdown and correlation, then select best sector."""
    universe = _pick_universe(market)
    selected_timeframe = _normalize_timeframe(timeframe, default="1y")

    analytics: list[dict[str, Any]] = []
    prices: dict[str, pd.Series] = {}
    data_trace: list[dict[str, Any]] = []
    trace_by_sector: dict[str, dict[str, Any]] = {}

    for sector_name, info in universe.items():
        index_ticker = info["index"]
        idx_df, idx_err = fetch_data(index_ticker, period=selected_timeframe)
        if idx_err or idx_df is None or idx_df.empty:
            data_trace.append(
                {
                    "stage": "sector_index",
                    "sector": sector_name,
                    "ticker": index_ticker,
                    "status": "failed",
                    "error": idx_err,
                    **({"error_type": idx_err.error_type} if getattr(idx_err, "error_type", None) else {}),
                }
            )
            continue

        close = _usable_close(idx_df)
        if len(close) < 2:
            data_trace.append(
                {
                    "stage": "sector_index",
                    "sector": sector_name,
                    "ticker": index_ticker,
                    "status": "failed",
                    "error": "At least two finite positive close observations are required",
                }
            )
            continue

        returns = close.pct_change(fill_method=None).dropna()
        start_price = float(close.iloc[0])
        end_price = float(close.iloc[-1])
        pct_return = ((end_price / start_price) - 1) * 100 if start_price else float("-inf")
        annualized_vol = float(returns.std() * np.sqrt(252) * 100) if not returns.empty else 0.0
        period_high = float(close.max())
        dist_from_high = ((end_price / period_high) - 1) * 100
        max_drawdown = _max_drawdown_pct(close)
        ma_signal = _moving_average_signal(close)

        # Raw score components. The composite is computed after the loop, once
        # every sector is known, so each term can be z-scored onto a common scale.
        risk_adjusted = pct_return / max(annualized_vol, 1e-6)
        drawdown_penalty = abs(max_drawdown)

        analytics.append(
            {
                "sector": sector_name,
                "index": index_ticker,
                "return_pct": round(pct_return, 2),
                "risk_volatility_pct": round(annualized_vol, 2),
                "distance_from_52w_high_pct": None,
                "distance_from_period_high_pct": round(dist_from_high, 2),
                "observed_window": _observed_window(close),
                "max_drawdown_pct": round(max_drawdown, 2),
                "moving_average_signal": ma_signal,
                "risk_adjusted_return": round(risk_adjusted, 3),
                "_risk_adjusted_raw": risk_adjusted,
                "_momentum_raw": pct_return,
                "_drawdown_raw": drawdown_penalty,
                "_last_date": close.index[-1],
            }
        )
        prices[sector_name] = close
        trace_entry = {
            "stage": "sector_index",
            "sector": sector_name,
            "ticker": index_ticker,
            "status": "ok",
            "window": selected_timeframe,
            "observed_window": _observed_window(close),
        }
        data_trace.append(trace_entry)
        trace_by_sector[sector_name] = trace_entry

    stale_sectors: list[str] = []
    if analytics:
        freshest_date = max(item["_last_date"] for item in analytics)
        for item in analytics:
            last_date = item.pop("_last_date")
            days_behind = (freshest_date - last_date).days
            is_stale = days_behind > STALE_AFTER_DAYS
            item["last_observed_date"] = last_date.strftime("%Y-%m-%d")
            item["days_behind_freshest"] = days_behind
            item["is_stale"] = is_stale
            if is_stale:
                stale_sectors.append(item["sector"])
                trace = trace_by_sector.get(item["sector"])
                if trace is not None:
                    trace["status"] = "stale"
                    trace["days_behind_freshest"] = days_behind

    _apply_composite_scores(analytics)
    analytics.sort(key=lambda item: item["composite_score"], reverse=True)
    best_sector = analytics[0] if analytics else None

    corr_df = pd.DataFrame(prices).ffill().dropna()
    corr_matrix = {}
    if not corr_df.empty and len(corr_df.columns) >= 2:
        corr_matrix = corr_df.pct_change(fill_method=None).dropna().corr().round(3).to_dict()

    return {
        "market": market,
        "timeframe": selected_timeframe,
        "sector_analytics": analytics,
        "best_sector": best_sector,
        "correlation_matrix": corr_matrix,
        "data_trace": data_trace,
        "confidence": None,
        "confidence_unavailable_reason": _CONFIDENCE_UNAVAILABLE,
        "coverage": {
            "universe_type": "configured sector indices; not all market sectors or constituents",
            "configured_indices": {name: info["index"] for name, info in universe.items()},
            "successful_sector_count": len(analytics),
            "configured_sector_count": len(universe),
            "requested_window": selected_timeframe,
        },
        "calculation_notes": {
            "period_high": "Maximum close in fetched observations, not an asserted 52-week high. Legacy distance_from_52w_high_pct is unavailable.",
            "moving_average_signal": "Current 50/200-observation SMA alignment, not a crossover event.",
            "ranking": "Cross-sectional z-scores: 0.50 risk-adjusted period return + 0.35 period return - 0.15 absolute maximum drawdown.",
            "staleness": "Relative to freshest fetched sector index only; equally old feeds may all be stale in absolute time.",
            "correlation": "Returns after forward filling fetched index series onto their union of dates.",
        },
        "stale_sectors": stale_sectors,
        "data_freshness_note": (
            f"{len(stale_sectors)} of {len(analytics)} sector indices are more than "
            f"{STALE_AFTER_DAYS} days behind the freshest fetched index "
            f"({', '.join(stale_sectors)}); rankings may compare mismatched windows "
            "for those sectors."
        )
        if stale_sectors
        else None,
    }


def _stock_score_components(stock_df) -> dict[str, float]:
    close = _usable_close(stock_df)
    if len(close) < 25:
        raise ValueError("At least 25 finite positive close observations are required for stock scoring")
    volume_score = 0.0
    if "Volume" in stock_df.columns:
        volume = pd.to_numeric(stock_df["Volume"], errors="coerce").reindex(close.index)
        volume = volume.where(np.isfinite(volume) & (volume >= 0))
        if volume.notna().any():
            recent_volume = volume.tail(10).mean()
            baseline_volume = volume.tail(50).mean()
            if pd.notna(recent_volume) and pd.notna(baseline_volume):
                volume_score = float(recent_volume / max(baseline_volume, 1))
    return {
        "latest_close_at_20_observation_high": float(close.iloc[-1] >= close.tail(20).max()),
        "close_change_20_observations_pct": float((close.iloc[-1] / close.iloc[-20] - 1) * 100),
        "volume_ratio_10_to_50": volume_score,
    }


def _score_stock(stock_df) -> float:
    if stock_df is None or stock_df.empty:
        return float("-inf")
    try:
        parts = _stock_score_components(stock_df)
    except ValueError:
        return float("-inf")
    return (100 * parts["latest_close_at_20_observation_high"]
            + parts["close_change_20_observations_pct"] + 5 * parts["volume_ratio_10_to_50"])


def find_sector_stock_pipeline(market: str = "india", top_n_sectors: int = 3, top_n_stocks: int = 3) -> dict[str, Any]:
    """Rank configured sector indices, then a bounded sample of their stocks."""
    universe = _pick_universe(market)
    for name, value in (("top_n_sectors", top_n_sectors), ("top_n_stocks", top_n_stocks)):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
            raise ValueError(f"{name} must be an integer between 1 and 10")

    sector_intel = analyze_sector_intelligence(market=market, timeframe="1y")
    sector_rankings = sector_intel.get("sector_analytics", [])
    chosen_sectors = sector_rankings[:top_n_sectors]
    sector_map = {item["sector"]: item for item in chosen_sectors}

    data_trace: list[dict[str, Any]] = list(sector_intel.get("data_trace", []))

    stock_candidates: list[dict[str, Any]] = []
    sampled_tickers: dict[str, list[str]] = {}
    for sector_name in sector_map:
        tickers = universe.get(sector_name, {}).get("tickers", [])
        sampled_tickers[sector_name] = tickers[: max(top_n_stocks * 2, top_n_stocks)]
        for ticker in sampled_tickers[sector_name]:
            stock_df, stock_err = fetch_data(ticker, period="1y")
            if stock_err or stock_df is None or stock_df.empty:
                data_trace.append({"stage": "stock", "ticker": ticker, "status": "failed", "error": stock_err, **({"error_type": stock_err.error_type} if getattr(stock_err, "error_type", None) else {})})
                continue

            try:
                score_parts = _stock_score_components(stock_df)
                quant = get_quant_analysis(stock_df, benchmark_ticker=("^NSEI" if ticker.endswith((".NS", ".BO")) else "^GSPC"))
            except ValueError as exc:
                data_trace.append({"stage": "stock", "ticker": ticker, "status": "failed", "error": str(exc)})
                continue
            try:
                alpha = calculate_alpha_metrics(stock_df, benchmark_ticker=("^NSEI" if ticker.endswith((".NS", ".BO")) else "^GSPC"))
            except ValueError as exc:
                alpha = {"error": str(exc)}
            alpha_error = alpha.get("error") if isinstance(alpha, dict) else "Alpha result unavailable"
            stock_candidates.append(
                {
                    "ticker": ticker,
                    "sector": sector_name,
                    "score": round(_score_stock(stock_df), 2),
                    "regime": quant.get("regime"),
                    "beta": quant.get("beta"),
                    "sharpe_ratio": quant.get("sharpe_ratio"),
                    "alpha": alpha.get("alpha_annualized_pct") if isinstance(alpha, dict) else None,
                    "alpha_verdict": alpha.get("verdict") if isinstance(alpha, dict) else None,
                    "breakout_filter": None,
                    "scoring_criteria": _STOCK_SCORE_DESCRIPTION,
                    "score_components": score_parts,
                    "observed_window": _observed_window(_usable_close(stock_df)),
                    "alpha_error": alpha_error,
                }
            )
            data_trace.append({
                "stage": "stock", "ticker": ticker,
                "status": "partial" if alpha_error else "ok", "window": "1y",
                "observed_window": _observed_window(_usable_close(stock_df)),
                **({"error": alpha_error, "unavailable_metric": "alpha"} if alpha_error else {}),
            })

    stock_candidates.sort(key=lambda item: item["score"], reverse=True)
    selected_stocks = stock_candidates[:top_n_stocks]

    strategy = {
        "name": "historical_score_ranking",
        "rule": _STOCK_SCORE_DESCRIPTION,
        "logic": "Rank sector indices by composite score; rank sampled stocks from selected sectors by stock score.",
        "status": "descriptive_historical_screen; no strategy confirmation is computed",
    }

    reproducibility = {
        "market": market,
        "sector_window": "1y",
        "stock_window": "1y",
        "top_n_sectors": top_n_sectors,
        "top_n_stocks": top_n_stocks,
        "sampled_tickers_by_sector": sampled_tickers,
        "universe_scope": "Configured ticker lists, first up to 2 * top_n_stocks per selected sector; not all market listings.",
    }

    return {
        "market": market,
        "sector_rankings": sector_rankings,
        "selected_sectors": chosen_sectors,
        "best_sector": sector_intel.get("best_sector"),
        "sector_correlation_matrix": sector_intel.get("correlation_matrix", {}),
        "sector_coverage": sector_intel.get("coverage", {}),
        "selected_stocks": selected_stocks,
        "strategy": strategy,
        "confidence": None,
        "confidence_unavailable_reason": _CONFIDENCE_UNAVAILABLE,
        "data_trace": data_trace,
        "reproducibility": reproducibility,
        "verdict": "MATCHING_HISTORICAL_SCREEN" if selected_stocks else "NO_MATCHING_HISTORY",
    }
