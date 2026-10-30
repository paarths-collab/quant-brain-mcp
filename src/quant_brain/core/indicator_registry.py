"""Explicit allowlist of curated indicators exposed through grouped MCP quant_brain.tools.

This is the single source of truth for the public indicator surface:
38 core indicators in 6 groups. Everything else under tools/indicators/
stays importable for research but is NOT exposed as an MCP tool.
"""

from __future__ import annotations

import importlib
from typing import Iterator

# group -> {"tool": mcp_tool_name, "indicators": {key: (module_path, func_name)}}
INDICATOR_GROUPS: dict[str, dict] = {
    "momentum": {
        "tool": "analyze_momentum",
        "indicators": {
            "rsi": ("quant_brain.tools.indicators.momentum.rsi", "get_rsi"),
            "macd": ("quant_brain.tools.indicators.momentum.macd", "get_macd"),
            "roc": ("quant_brain.tools.indicators.momentum.roc", "get_roc"),
            "cci": ("quant_brain.tools.indicators.momentum.cci", "get_cci"),
            "stoch": ("quant_brain.tools.indicators.momentum.stoch", "get_stoch"),
            "stochrsi": ("quant_brain.tools.indicators.momentum.stochrsi", "get_stochrsi"),
            "tsi": ("quant_brain.tools.indicators.momentum.tsi", "get_tsi"),
            "willr": ("quant_brain.tools.indicators.momentum.willr", "get_willr"),
        },
    },
    "technical_levels": {
        "tool": "analyze_technical_levels",
        "indicators": {
            "sma": ("quant_brain.tools.indicators.overlap.sma", "get_sma"),
            "ema": ("quant_brain.tools.indicators.overlap.ema", "get_ema"),
            "hma": ("quant_brain.tools.indicators.overlap.hma", "get_hma"),
            "kama": ("quant_brain.tools.indicators.overlap.kama", "get_kama"),
            "ichimoku": ("quant_brain.tools.indicators.overlap.ichimoku", "get_ichimoku"),
            "supertrend": ("quant_brain.tools.indicators.overlap.supertrend", "get_supertrend"),
            "vwap": ("quant_brain.tools.indicators.overlap.vwap", "get_vwap"),
            "vwma": ("quant_brain.tools.indicators.overlap.vwma", "get_vwma"),
        },
    },
    "trend": {
        "tool": "analyze_trend",
        "indicators": {
            "adx": ("quant_brain.tools.indicators.trend.adx", "get_adx"),
            "aroon": ("quant_brain.tools.indicators.trend.aroon", "get_aroon"),
            "chop": ("quant_brain.tools.indicators.trend.chop", "get_chop"),
            "psar": ("quant_brain.tools.indicators.trend.psar", "get_psar"),
            "vortex": ("quant_brain.tools.indicators.trend.vortex", "get_vortex"),
            "zigzag": ("quant_brain.tools.indicators.trend.zigzag", "get_zigzag"),
        },
    },
    "volatility": {
        "tool": "analyze_volatility",
        "indicators": {
            "atr": ("quant_brain.tools.indicators.volatility.atr", "get_atr"),
            "bbands": ("quant_brain.tools.indicators.volatility.bbands", "get_bbands"),
            "donchian": ("quant_brain.tools.indicators.volatility.donchian", "get_donchian"),
            "kc": ("quant_brain.tools.indicators.volatility.kc", "get_kc"),
            "stdev": ("quant_brain.tools.indicators.volatility.stdev", "get_stdev"),
            "ui": ("quant_brain.tools.indicators.volatility.ui", "get_ui"),
        },
    },
    "volume": {
        "tool": "analyze_volume",
        "indicators": {
            "obv": ("quant_brain.tools.indicators.volume.obv", "get_obv"),
            "cmf": ("quant_brain.tools.indicators.volume.cmf", "get_cmf"),
            "mfi": ("quant_brain.tools.indicators.volume.mfi", "get_mfi"),
            "ad": ("quant_brain.tools.indicators.volume.ad", "get_ad"),
            "pvt": ("quant_brain.tools.indicators.volume.pvt", "get_pvt"),
        },
    },
    "statistics": {
        "tool": "analyze_statistics",
        "indicators": {
            "log_return": ("quant_brain.tools.indicators.misc.log_return", "get_log_return"),
            "zscore": ("quant_brain.tools.indicators.misc.zscore", "get_zscore"),
            "skew": ("quant_brain.tools.indicators.misc.skew", "get_skew"),
            "kurtosis": ("quant_brain.tools.indicators.misc.kurtosis", "get_kurtosis"),
            "entropy": ("quant_brain.tools.indicators.misc.entropy", "get_entropy"),
        },
    },
}


def _resolve(module_path: str, func_name: str):
    """Lazily import an indicator callable (keeps server cold-start fast)."""
    return getattr(importlib.import_module(module_path), func_name)


def iter_all_indicators() -> Iterator[tuple[str, str, str, str]]:
    """Yield (key, module_path, func_name, group) for every allowlisted indicator."""
    for group, spec in INDICATOR_GROUPS.items():
        for key, (module_path, func_name) in spec["indicators"].items():
            yield key, module_path, func_name, group


def run_group(
    group: str, ticker: str, indicators: list[str] | None = None, period: str = "2y"
) -> dict:
    """Run all (or a subset of) indicators in a group against one ticker.

    Data is fetched once; each indicator runs isolated so a single failure
    cannot take down the whole group. `period` selects the history window
    (e.g. "6mo", "1y", "5y", "10y") -- see quant_brain.core.data_loader.VALID_PERIODS.
    """
    from quant_brain.core import data_loader
    from quant_brain.utils.serializer import serialize_output
    from quant_brain.core.indicator_metadata import history_metadata, indicator_metadata, finite_value_count

    spec = INDICATOR_GROUPS[group]
    available = spec["indicators"]

    if indicators:
        requested = [str(i).strip().lower() for i in indicators]
    else:
        requested = list(available)
    unknown = [k for k in requested if k not in available]
    selected = [k for k in requested if k in available]

    df, err = data_loader.fetch_data(ticker, period=period)
    if err:
        failure = {
            "ticker": ticker,
            "group": group,
            "error": str(err),
            "indicators": {},
            "unknown_indicators": unknown,
        }
        error_type = getattr(err, "error_type", None)
        if error_type is not None:  # omitted, not invented, when the fetch could not classify it
            failure["error_type"] = error_type
        return failure

    results: dict[str, object] = {}
    metadata = history_metadata(df, period) if df is not None else {}
    has_rows = df is not None and not df.empty
    no_data_message = f"no price data returned for {ticker}/{period}"
    calculations = {}
    for key in selected:
        module_path, func_name = available[key]
        try:
            func = _resolve(module_path, func_name)
            calculations[key] = indicator_metadata(key, func)
            if not has_rows:
                # The provider answered with zero rows: say so, rather than letting
                # the indicator fail on a None/empty frame.
                results[key] = {"error": no_data_message, "error_type": "no_data"}
                calculations[key]["status"] = "error"
                continue
            results[key] = serialize_output(func(df))
            count = finite_value_count(results[key])
            calculations[key]["finite_output_values"] = count
            if count == 0 and not (isinstance(results[key], dict) and "error" in results[key]):
                results[key] = {"error": "No finite values in the returned window; insufficient history, undefined calculation, or no recent pivot."}
            calculations[key]["status"] = "error" if isinstance(results[key], dict) and "error" in results[key] else "ok"
        except Exception as exc:
            results[key] = {"error": f"{key} failed: {exc}"}
            calculations.setdefault(key, {})["status"] = "error"

    return {
        "ticker": ticker,
        "group": group,
        "indicators": results,
        "metadata": metadata,
        "indicator_metadata": calculations,
        "unknown_indicators": unknown,
    }
