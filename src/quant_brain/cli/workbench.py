"""Offline research workbench: reproducible CSVs and a JSON report, no model required."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from quant_brain.core.workbench import demo_prices, read_prices_csv, run_backtest, save_run


def report_payload(result: dict[str, Any], *, symbol: str, source: str) -> dict[str, Any]:
    """Produce strict JSON; pandas converts missing trade P&L values to null."""
    return {
        "schema_version": 1,
        "symbol": symbol,
        "source": source,
        "summary": result["summary"],
        "assumptions": result["assumptions"],
        "equity": json.loads(result["equity"].reset_index().to_json(orient="records", date_format="iso")),
        "trades": json.loads(result["trades"].to_json(orient="records", date_format="iso")),
    }


def export_result(result: dict[str, Any], prices: pd.DataFrame, output_dir: Path, *, symbol: str, source: str) -> None:
    """Write explicit filenames so results are easy to inspect or present."""
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "report.json").write_text(
        json.dumps(report_payload(result, symbol=symbol, source=source), indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    prices.to_csv(output_dir / "prices.csv", index_label="Date")
    result["equity"].to_csv(output_dir / "equity.csv", index_label="Date")
    result["trades"].to_csv(output_dir / "trades.csv", index=False)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    for name, description in (("demo", "Run deterministic synthetic data without network access"), ("backtest", "Run a local OHLCV CSV")):
        command = commands.add_parser(name, help=description)
        if name == "backtest":
            command.add_argument("csv", type=Path)
            command.add_argument("--symbol", default="", help="Select a symbol in multi-symbol NSE CSVs")
        command.add_argument("--fast", type=int, default=20)
        command.add_argument("--slow", type=int, default=50)
        command.add_argument("--cash", type=float, default=100000.0)
        command.add_argument("--cost-bps", type=float, default=10.0, help="Combined commission/slippage cost in basis points on each buy and sell")
        command.add_argument("--output-dir", type=Path, default=Path(".quant-brain/demo-export"))
        command.add_argument("--save-db", type=Path, help="Also persist a run to this local SQLite database")
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "demo":
            prices = demo_prices()
            symbol = "SYNTHETIC"
        else:
            prices = read_prices_csv(args.csv, symbol=args.symbol or None)
            symbol = prices.attrs.get("symbol") or args.symbol.strip().upper() or "CSV"
        source = str(prices.attrs.get("source", "User-supplied CSV"))
        result = run_backtest(prices, fast=args.fast, slow=args.slow, initial_cash=args.cash, cost_bps=args.cost_bps)
        export_result(result, prices, args.output_dir, symbol=symbol, source=source)
        saved_id = save_run(result, args.save_db, symbol=symbol, source=source) if args.save_db else None
        print(json.dumps({"symbol": symbol, "source": source, "summary": result["summary"], "output_dir": str(args.output_dir), "saved_run_id": saved_id}, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, TypeError, sqlite3.Error) as exc:
        print(f"Cannot run backtest: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
