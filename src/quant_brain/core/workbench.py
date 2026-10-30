"""Free, offline-first daily-price research with reproducible calculations.

This module only needs pandas, NumPy and the Python standard library. It never
downloads prices or places orders. Demo prices are synthetic, CSV prices retain
their input provenance, and all backtest decisions execute on the next bar.
"""

from __future__ import annotations

import io
import json
import math
from pathlib import Path
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import numpy as np
import pandas as pd


PRICE_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
TRADE_COLUMNS = ["date", "side", "price", "shares", "fee", "cash", "equity", "realized_pnl"]
DEMO_SOURCE = "Synthetic demo (deterministic; not market data)"


def _column_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


_ALIASES = {
    "Date": ("date", "timestamp", "traddt", "chtimestamp"),
    "Open": ("open", "openprice", "opnpric", "chopeningprice"),
    "High": ("high", "highprice", "hghpric", "chtradehighprice"),
    "Low": ("low", "lowprice", "lwpric", "chtradelowprice"),
    "Close": ("close", "closeprice", "closingprice", "clspric", "chclosingprice"),
    "Volume": ("volume", "tottrdqty", "ttltradgvol", "tottradedqty", "chtottradedqty", "totaltradedquantity", "totaltradedqty"),
    "Symbol": ("symbol", "tckrsymb", "chsymbol"),
    "Series": ("series", "sctysrs", "chseries"),
}


def _normal_symbol(value: Any) -> str:
    return str(value).strip().upper().removesuffix(".NS")


def validate_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """Return sorted daily OHLCV data, rejecting ambiguous or invalid records."""
    if not isinstance(prices, pd.DataFrame) or prices.empty:
        raise ValueError("Price data is empty; provide at least one daily OHLCV row.")
    missing = [column for column in PRICE_COLUMNS if column not in prices.columns]
    if missing:
        raise ValueError("Missing required price columns: " + ", ".join(missing))
    frame = prices.loc[:, PRICE_COLUMNS].copy()
    frame.attrs = dict(prices.attrs)
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError("Prices must have a DatetimeIndex containing daily dates.")
    if frame.index.hasnans:
        raise ValueError("Every price row needs a valid date.")
    # A daily series must contain one observation per calendar date. Preserve
    # the provider's local date rather than shifting an exchange day to UTC.
    if frame.index.tz is not None:
        frame.index = frame.index.tz_localize(None)
    frame.index = frame.index.normalize()
    frame.index.name = "Date"
    if frame.index.has_duplicates:
        raise ValueError("Duplicate dates found; provide one instrument and one row per day.")
    try:
        frame = frame.astype({column: float for column in PRICE_COLUMNS})
    except (ValueError, TypeError) as exc:
        raise ValueError("OHLCV values must be numeric.") from exc
    if not np.isfinite(frame.to_numpy()).all():
        raise ValueError("OHLCV values must be finite; missing values are not filled automatically.")
    if (frame[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError("Open, High, Low and Close prices must be positive.")
    if (frame["Volume"] < 0).any():
        raise ValueError("Volume cannot be negative.")
    tolerance = frame["High"].abs() * 1e-10
    if ((frame["High"] + tolerance < frame[["Open", "Low", "Close"]].max(axis=1)) |
            (frame["Low"] - tolerance > frame[["Open", "High", "Close"]].min(axis=1))).any():
        raise ValueError("Invalid OHLC row: Low must be at or below Open/Close and High at or above them.")
    return frame.sort_index()


def read_prices_csv(source: str | Path | io.BytesIO | io.StringIO, symbol: str | None = None) -> pd.DataFrame:
    """Read ordinary OHLCV, NSE historical, legacy bhavcopy or UDiFF CSV.

    Multi-symbol files require an explicit symbol. Where a series column exists,
    only NSE EQ rows are accepted. A single bhavcopy is a snapshot: concatenate
    several daily files before attempting a time-series backtest.
    """
    try:
        raw = pd.read_csv(source, encoding="utf-8-sig", thousands=",")
    except (pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError) as exc:
        raise ValueError("Could not read a UTF-8 CSV with a header row.") from exc
    normal_columns = {_column_key(column): column for column in raw.columns}
    mapping: dict[Any, str] = {}
    for canonical, aliases in _ALIASES.items():
        for alias in aliases:
            if alias in normal_columns:
                mapping[normal_columns[alias]] = canonical
                break
    raw = raw.rename(columns=mapping)
    missing = [column for column in ["Date", *PRICE_COLUMNS] if column not in raw.columns]
    if missing:
        raise ValueError("CSV is missing required columns: " + ", ".join(missing))
    if "Series" in raw.columns:
        raw = raw[raw["Series"].astype(str).str.strip().str.upper().eq("EQ")]
        if raw.empty:
            raise ValueError("The CSV contains no EQ-series cash-equity rows.")
    selected_symbol = _normal_symbol(symbol) if symbol else None
    if "Symbol" in raw.columns:
        symbols = raw["Symbol"].map(_normal_symbol)
        available = sorted(symbols.unique())
        if symbol:
            selected_symbol = _normal_symbol(symbol)
            raw = raw[symbols.eq(selected_symbol)]
            if raw.empty:
                raise ValueError(f"Symbol {selected_symbol} is not present in this CSV.")
        elif len(available) > 1:
            raise ValueError("This CSV contains multiple symbols; select a symbol explicitly.")
        elif available:
            selected_symbol = available[0]
    if raw.empty:
        raise ValueError("Price data is empty after selecting the instrument.")
    try:
        # Numeric slash dates are ambiguous across locales. Parse only formats
        # whose ordering is explicit; never infer or change ordering per row.
        date_text = raw["Date"].astype(str).str.strip()
        iso = date_text.str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
        named_month = date_text.str.fullmatch(r"[0-9]{1,2}-[A-Za-z]{3}-[0-9]{4}")
        if not (iso | named_month).all():
            raise ValueError("Ambiguous or unsupported date format")
        dates = pd.Series(pd.NaT, index=raw.index, dtype="datetime64[ns]")
        dates.loc[iso] = pd.to_datetime(date_text.loc[iso], format="%Y-%m-%d", errors="raise")
        dates.loc[named_month] = pd.to_datetime(date_text.loc[named_month], format="%d-%b-%Y", errors="raise")
        frame = raw.loc[:, PRICE_COLUMNS].copy()
        frame.index = pd.DatetimeIndex(dates, name="Date")
    except (ValueError, TypeError) as exc:
        raise ValueError("CSV dates must use YYYY-MM-DD or DD-Mon-YYYY; ambiguous numeric dates are not guessed.") from exc
    for column in PRICE_COLUMNS:
        if frame[column].dtype == object:
            frame[column] = frame[column].astype(str).str.replace(",", "", regex=False).str.strip()
    frame.attrs["source"] = "User-supplied CSV (price adjustment status unverified)"
    frame.attrs["price_adjustment"] = "unverified"
    if selected_symbol:
        frame.attrs["symbol"] = selected_symbol
    return validate_prices(frame)


def demo_prices() -> pd.DataFrame:
    """Generate the same 504 fictional business-day observations on every run."""
    rng = np.random.default_rng(20241028)
    count = 504
    day = np.arange(count)
    returns = 0.0003 + 0.0028 * np.sin(day / 31) + rng.normal(0, 0.009, count)
    close = 100 * np.exp(np.cumsum(returns))
    previous = np.r_[100.0, close[:-1]]
    opening = previous * np.exp(rng.normal(0, 0.002, count))
    spread = rng.uniform(0.002, 0.012, count)
    frame = pd.DataFrame({
        "Open": opening,
        "High": np.maximum(opening, close) * (1 + spread),
        "Low": np.minimum(opening, close) * (1 - spread),
        "Close": close,
        "Volume": rng.integers(100_000, 900_000, count),
    }, index=pd.bdate_range("2023-01-02", periods=count, name="Date"))
    frame.attrs = {"source": DEMO_SOURCE, "symbol": "SYNTHETIC", "price_adjustment": "synthetic"}
    return validate_prices(frame)


def _validate_windows(fast: int, slow: int) -> None:
    if any(isinstance(value, bool) or not isinstance(value, (int, np.integer)) for value in (fast, slow)):
        raise ValueError("SMA windows must be whole numbers.")
    if not 1 <= fast < slow:
        raise ValueError("SMA windows must satisfy 1 <= fast < slow.")


def add_indicators(prices: pd.DataFrame, fast: int = 20, slow: int = 50) -> pd.DataFrame:
    """Add trailing SMA/EMA, Wilder-style RSI(14), and annualized volatility %."""
    _validate_windows(fast, slow)
    frame = validate_prices(prices)
    close = frame["Close"]
    frame["sma_fast"] = close.rolling(fast, min_periods=fast).mean()
    frame["sma_slow"] = close.rolling(slow, min_periods=slow).mean()
    frame["ema_fast"] = close.ewm(span=fast, adjust=False, min_periods=fast).mean()
    delta = close.diff()
    gains = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    losses = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    ratio = gains / losses.replace(0, np.nan)
    rsi = 100 - 100 / (1 + ratio)
    rsi = rsi.mask(losses.eq(0) & gains.gt(0), 100.0)
    frame["rsi"] = rsi.mask(losses.eq(0) & gains.eq(0), 50.0)
    frame["volatility"] = np.log(close / close.shift(1)).rolling(20, min_periods=20).std(ddof=1) * np.sqrt(252) * 100
    return frame


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number.")
    try:
        number = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number.")
    return number


def run_backtest(
    prices: pd.DataFrame, fast: int = 20, slow: int = 50,
    initial_cash: float = 100_000.0, cost_bps: float = 10.0,
) -> dict[str, Any]:
    """Backtest an integer-share, long-only SMA trend rule at next-bar opens.

    A close-time fast SMA above the slow SMA targets a long position on the next
    available bar; otherwise the target is cash. Fees model combined commission
    and slippage as a fraction of each fill's notional. Open positions remain
    marked to the last close, rather than assuming a free terminal liquidation.
    """
    from quant_brain.core.symbols import require_equity_symbols
    require_equity_symbols(prices.attrs.get('symbol'))
    frame = add_indicators(prices, fast, slow)
    initial_cash = _finite_number(initial_cash, "Initial cash")
    cost_bps = _finite_number(cost_bps, "Trading cost")
    if initial_cash <= 0:
        raise ValueError("Initial cash must be positive.")
    if not 0 <= cost_bps <= 1000:
        raise ValueError("Trading cost must be between 0 and 1000 basis points per fill.")
    if len(frame) <= slow:
        raise ValueError(f"At least {slow + 1} rows are required for this slow window and next-bar execution.")
    rate = cost_bps / 10_000
    signal = (frame["sma_fast"] > frame["sma_slow"]).shift(1, fill_value=False).to_numpy()
    opening, closing = frame["Open"].to_numpy(), frame["Close"].to_numpy()
    cash, shares, entry_basis, fees = initial_cash, 0, 0.0, 0.0
    equity_values: list[float] = []
    trade_rows: list[dict[str, Any]] = []
    for i, (date, price, close, long_signal) in enumerate(zip(frame.index, opening, closing, signal)):
        side, count, fee, realized = None, 0, 0.0, None
        if long_signal and shares == 0:
            count = math.floor(cash / (price * (1 + rate)))
            if count > 0:
                side = "BUY"
                fee = count * price * rate
                entry_basis = count * price + fee
                cash -= entry_basis
                # Floating-point cancellation may leave tiny negative pennies.
                cash = max(0.0, cash)
                shares = count
        elif not long_signal and shares:
            side, count = "SELL", shares
            fee = count * price * rate
            proceeds = count * price - fee
            realized = proceeds - entry_basis
            cash += proceeds
            shares, entry_basis = 0, 0.0
        if side:
            fees += fee
            trade_rows.append({
                "date": date, "side": side, "price": float(price), "shares": int(count),
                "fee": float(fee), "cash": float(cash),
                "equity": float(cash + shares * price), "realized_pnl": realized,
            })
        equity_values.append(float(cash + shares * close))
    # Match the strategy's warm-up and charge the same one-way entry friction.
    benchmark_shares = math.floor(initial_cash / (opening[slow] * (1 + rate)))
    benchmark_cash = initial_cash - benchmark_shares * opening[slow] * (1 + rate)
    benchmark = np.full(len(frame), initial_cash, dtype=float)
    benchmark[slow:] = benchmark_cash + benchmark_shares * closing[slow:]
    curve = pd.DataFrame({"equity": equity_values, "benchmark": benchmark}, index=frame.index)
    curve["drawdown"] = curve["equity"] / curve["equity"].cummax().clip(lower=initial_cash) - 1
    returns = curve["equity"].pct_change().iloc[slow:]
    return_std = float(returns.std(ddof=1))
    sharpe = float(returns.mean() / return_std * np.sqrt(252)) if math.isfinite(return_std) and return_std > 1e-12 else None
    trades = pd.DataFrame(trade_rows, columns=TRADE_COLUMNS)
    closed_pnls = [row["realized_pnl"] for row in trade_rows if row["side"] == "SELL"]
    summary = {
        "initial_cash": initial_cash, "final_equity": equity_values[-1],
        "total_return_pct": (equity_values[-1] / initial_cash - 1) * 100,
        "benchmark_return_pct": (float(benchmark[-1]) / initial_cash - 1) * 100,
        "max_drawdown_pct": float(curve["drawdown"].min()) * 100,
        "sharpe_ratio": sharpe, "trade_count": len(trade_rows), "completed_trades": len(closed_pnls),
        "win_rate_pct": sum(pnl > 0 for pnl in closed_pnls) / len(closed_pnls) * 100 if closed_pnls else None,
        "fees_paid": float(fees), "open_position_shares": int(shares), "ending_cash": float(cash),
        "unrealized_pnl": float(shares * closing[-1] - entry_basis) if shares else 0.0,
        "start_date": frame.index[0].date().isoformat(), "end_date": frame.index[-1].date().isoformat(),
        "observations": len(frame), "source": str(prices.attrs.get("source", "Caller-supplied prices")),
        "fast": int(fast), "slow": int(slow), "cost_bps": cost_bps,
    }
    assumptions = [
        "Daily bars; signals use only completed closes and execute at the next available bar's Open.",
        "Long-only, integer shares, no leverage, no shorting, and no cash interest.",
        f"Each fill charges {cost_bps:g} bps of notional as a combined commission/slippage approximation; taxes and market impact are excluded.",
        "Buy-and-hold starts at the first post-warm-up Open and pays the same entry cost.",
        "Open positions are marked to the final Close; no terminal sale or terminal exit fee is assumed.",
        "Sharpe uses 252 observations/year, zero risk-free rate, and excludes the warm-up period; it is unavailable for constant returns.",
        "CSV adjustment status is unverified: splits/dividends and missing sessions can distort results. Business days in synthetic data are not an exchange holiday calendar.",
        "This single in-sample strategy comparison is not an out-of-sample test or an investment recommendation.",
    ]
    return {"summary": summary, "equity": curve, "trades": trades, "assumptions": assumptions}


def _json_records(frame: pd.DataFrame, *, include_index: bool = False) -> list[dict[str, Any]]:
    if include_index:
        frame = frame.rename_axis("date").reset_index()
    return json.loads(frame.to_json(orient="records", date_format="iso", double_precision=15))


def save_run(result: dict[str, Any], db_path: str | Path, *, symbol: str, source: str) -> str:
    """Persist a complete run locally; no credentials or external services needed."""
    if not str(symbol).strip() or not str(source).strip():
        raise ValueError("A symbol/label and data source are required when saving a run.")
    summary_json = json.dumps(result["summary"], allow_nan=False)
    artifact_json = json.dumps({
        "equity": _json_records(result["equity"], include_index=True),
        "trades": _json_records(result["trades"]), "assumptions": result["assumptions"],
    }, allow_nan=False)
    target = Path(db_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(target, timeout=10) as connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS workbench_runs (
            run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, symbol TEXT NOT NULL,
            source TEXT NOT NULL, summary_json TEXT NOT NULL, artifact_json TEXT NOT NULL
        )""")
        connection.execute("INSERT INTO workbench_runs VALUES (?, ?, ?, ?, ?, ?)",
                           (run_id, created_at, str(symbol).strip(), str(source).strip(), summary_json, artifact_json))
    return run_id


def list_runs(db_path: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    """List saved run summaries, newest first; a missing database is empty."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("Run limit must be a whole number between 1 and 1000.")
    target = Path(db_path).expanduser()
    if not target.exists():
        return []
    with sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True, timeout=10) as connection:
        table = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='workbench_runs'").fetchone()
        if not table:
            return []
        rows = connection.execute("SELECT run_id, created_at, symbol, source, summary_json FROM workbench_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [{"run_id": row[0], "created_at": row[1], "symbol": row[2], "source": row[3], "summary": json.loads(row[4])} for row in rows]


def load_run(db_path: str | Path, run_id: str) -> dict[str, Any]:
    """Retrieve saved equity and fills so a recorded analysis can be inspected."""
    target = Path(db_path).expanduser()
    if not target.exists():
        raise ValueError("Saved run was not found.")
    with sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True, timeout=10) as connection:
        row = connection.execute("SELECT created_at, symbol, source, summary_json, artifact_json FROM workbench_runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise ValueError("Saved run was not found.")
    artifact = json.loads(row[4])
    curve = pd.DataFrame(artifact["equity"])
    curve.index = pd.DatetimeIndex(pd.to_datetime(curve.pop("date")), name="Date")
    trades = pd.DataFrame(artifact["trades"], columns=TRADE_COLUMNS)
    if not trades.empty:
        trades["date"] = pd.to_datetime(trades["date"])
    return {"run_id": run_id, "created_at": row[0], "symbol": row[1], "source": row[2],
            "summary": json.loads(row[3]), "equity": curve, "trades": trades,
            "assumptions": artifact["assumptions"]}
