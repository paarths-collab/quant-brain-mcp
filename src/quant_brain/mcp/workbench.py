"""Local, stdio-only MCP interface for the research workbench.

No tool connects to a data feed, executes orders, or calls a model.
"""
from __future__ import annotations

import csv
import io
import math
from typing import Any

import numpy as np
import pandas as pd
from mcp.server.fastmcp import FastMCP
from quant_brain.core.tool_policy import annotations_for
from quant_brain.core.symbols import require_equity_symbols

from quant_brain.core.workbench import demo_prices, read_prices_csv, run_backtest

mcp = FastMCP("Quant Brain Research Workbench")
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ROWS = 10_000
MAX_EQUITY_ROWS = 200
MAX_TRADE_ROWS = 200


def _json_safe(value: Any) -> Any:
    """Convert pandas/numpy scalars and non-finite values to JSON values."""
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    if value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _table(frame: pd.DataFrame, limit: int, *, sample: bool = False) -> dict[str, Any]:
    total = len(frame)
    if total > limit:
        if sample:
            frame = frame.iloc[np.linspace(0, total - 1, limit, dtype=int)]
        else:
            frame = frame.iloc[:limit]
    # Preserve a meaningful date index in the response without adding a default index.
    if not isinstance(frame.index, pd.RangeIndex):
        frame = frame.reset_index()
    return {"rows": _json_safe(frame.to_dict(orient="records")),
            "total_rows": total, "returned_rows": len(frame), "truncated": total > limit}


def _result(prices: pd.DataFrame, fast: int, slow: int, initial_cash: float, cost_bps: float, source: Any) -> dict[str, Any]:
    result = run_backtest(prices, fast=fast, slow=slow, initial_cash=initial_cash, cost_bps=cost_bps)
    return _json_safe({
        "source": source,
        "summary": result["summary"],
        "assumptions": result["assumptions"],
        "equity": _table(result["equity"], MAX_EQUITY_ROWS, sample=True),
        "trades": _table(result["trades"], MAX_TRADE_ROWS),
    })


def _error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, (ValueError, TypeError)):
        return {"error": "invalid_input", "message": str(exc)}
    return {"error": "internal_error", "message": "Unable to run the backtest."}


@mcp.tool(annotations=annotations_for("demo_backtest"))
def demo_backtest(fast: int = 20, slow: int = 50, initial_cash: float = 100000.0, cost_bps: float = 10.0) -> dict[str, Any]:
    """Run a moving-average backtest on generated synthetic prices, not market data."""
    try:
        prices = demo_prices()
        return _result(prices, fast, slow, initial_cash, cost_bps,
                       {"kind": "synthetic_demo", "description": "Generated synthetic prices; not market data."})
    except Exception as exc:
        return _error(exc)


@mcp.tool(annotations=annotations_for("backtest_csv"))
def backtest_csv(csv_text: str, symbol: str | None = None, fast: int = 20, slow: int = 50,
                 initial_cash: float = 100000.0, cost_bps: float = 10.0) -> dict[str, Any]:
    """Backtest supplied CSV text. Maximum 2 MiB UTF-8 and 10,000 price rows; no file access."""
    try:
        if len(csv_text.encode("utf-8")) > MAX_CSV_BYTES:
            raise ValueError("CSV text exceeds the 2 MiB UTF-8 limit.")
        try:
            rows = csv.reader(io.StringIO(csv_text), strict=True)
            if sum(1 for row in rows if row) > MAX_ROWS + 1:  # Header plus data rows.
                raise ValueError("CSV exceeds the 10,000 price row limit.")
        except csv.Error as exc:
            raise ValueError("Invalid CSV text.") from exc
        require_equity_symbols(symbol)
        prices = read_prices_csv(io.StringIO(csv_text), symbol=symbol)
        require_equity_symbols(prices.attrs.get("symbol"))
        if len(prices) > MAX_ROWS:
            raise ValueError("CSV exceeds the 10,000 price row limit.")
        return _result(prices, fast, slow, initial_cash, cost_bps,
                       {"kind": "user_supplied_csv", "symbol": prices.attrs.get("symbol") or symbol})
    except Exception as exc:
        return _error(exc)


@mcp.tool(annotations=annotations_for("describe_data_sources"))
def describe_data_sources() -> dict[str, Any]:
    """Describe available and external data sources without making network requests."""
    return {"sources": [
        {"name": "Synthetic demo", "status": "available locally", "description": "Generated prices for demonstration; not market data."},
        {"name": "CSV text", "status": "available locally", "description": "User-supplied historical OHLCV data; no file or network access by this tool."},
        {"name": "NSE MCP", "status": "external reference only; not integrated", "url": "https://www.nseindia.com/nse-mcp", "historical_endpoint": "https://mcp.nseindia.in/bhavcopy/cm/mcp"},
    ], "note": "No source is contacted by this tool. Backtests do not place orders."}


if __name__ == "__main__":
    mcp.run(transport="stdio")
