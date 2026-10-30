"""CLI regression coverage for CSV metadata."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]


def test_single_symbol_csv_preserves_identity_in_report_and_database(tmp_path):
    dates = pd.date_range("2020-01-01", periods=100, freq="D")
    frame = pd.DataFrame({"Date": dates.strftime("%Y-%m-%d"), "Symbol": "TCS",
                          "Open": range(100, 200), "High": range(101, 201),
                          "Low": range(99, 199), "Close": range(100, 200), "Volume": 1000})
    csv_path = tmp_path / "prices.csv"
    output_dir = tmp_path / "report"
    db = tmp_path / "runs.sqlite"
    frame.to_csv(csv_path, index=False)
    proc = subprocess.run([sys.executable, str(ROOT / "src/quant_brain/cli/workbench.py"), "backtest", str(csv_path),
                           "--output-dir", str(output_dir), "--save-db", str(db)],
                          cwd=ROOT, capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout)["symbol"] == "TCS"
    assert json.loads((output_dir / "report.json").read_text())["symbol"] == "TCS"
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT symbol FROM workbench_runs").fetchone()[0] == "TCS"
