"""Real entrypoint checks for the model-free local demo."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_cli_demo_exports_strict_json_and_reproducible_prices(tmp_path):
    output = tmp_path / "evidence"
    completed = subprocess.run(
        [sys.executable, str(ROOT / "src/quant_brain/cli/workbench.py"), "demo", "--output-dir", str(output), "--save-db", str(tmp_path / "runs.sqlite3")],
        cwd=ROOT, text=True, capture_output=True, timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    printed = json.loads(completed.stdout)
    assert printed["symbol"] == "SYNTHETIC"
    assert printed["saved_run_id"]
    report = json.loads((output / "report.json").read_text(), parse_constant=lambda value: pytest.fail(f"Invalid JSON constant: {value}"))
    assert report["symbol"] == "SYNTHETIC"
    assert report["summary"]["observations"] > 50
    assert len(report["equity"]) == report["summary"]["observations"]
    assert {p.name for p in output.iterdir()} == {"report.json", "prices.csv", "equity.csv", "trades.csv"}
    replay = subprocess.run([sys.executable, str(ROOT / "src/quant_brain/cli/workbench.py"), "backtest", str(output / "prices.csv"), "--output-dir", str(tmp_path / "replay")], cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert replay.returncode == 0, replay.stderr
    assert json.loads(replay.stdout)["summary"]["final_equity"] == pytest.approx(printed["summary"]["final_equity"])


def test_cli_rejects_bad_windows_without_creating_exports(tmp_path):
    completed = subprocess.run([sys.executable, str(ROOT / "src/quant_brain/cli/workbench.py"), "demo", "--fast", "50", "--slow", "20", "--output-dir", str(tmp_path / "invalid")], cwd=ROOT, text=True, capture_output=True, timeout=30)
    assert completed.returncode == 2
    assert "Cannot run backtest" in completed.stderr
    assert not (tmp_path / "invalid").exists()


def test_dashboard_demo_save_and_invalid_parameters(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("QUANT_WORKBENCH_DB", str(tmp_path / "ui.sqlite3"))
    app = AppTest.from_file(str(ROOT / "src/quant_brain/ui/workbench.py"), default_timeout=20).run()
    assert not app.exception
    assert not app.error
    assert any("SYNTHETIC DEMO" in item.value for item in app.warning)
    assert len(app.metric) >= 4
    app.button(key="save_run").click().run()
    assert not app.exception
    assert any("Saved run" in item.value for item in app.success)
    app.number_input(key="fast").set_value(80).run()
    assert not app.exception
    assert any("Cannot run this configuration" in item.value for item in app.error)


def test_dashboard_csv_mode_waits_for_input(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("QUANT_WORKBENCH_DB", str(tmp_path / "ui.sqlite3"))
    app = AppTest.from_file(str(ROOT / "src/quant_brain/ui/workbench.py"), default_timeout=20).run()
    app.radio(key="price_source").set_value("Upload price CSV").run()
    assert not app.exception
    assert any("Upload a CSV" in item.value for item in app.info)
    assert not app.metric


def test_dashboard_live_mode_does_not_fetch_until_clicked(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("QUANT_WORKBENCH_DB", str(tmp_path / "ui.sqlite3"))
    app = AppTest.from_file(str(ROOT / "src/quant_brain/ui/workbench.py"), default_timeout=20).run()
    app.radio(key="price_source").set_value("Yahoo history · optional network").run()
    assert not app.exception
    assert any("No external request" in item.value for item in app.info)
    assert not app.metric


def test_dashboard_corrupt_journal_is_reported_without_crashing(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    database = tmp_path / "corrupt.sqlite3"
    database.write_bytes(b"this is not sqlite")
    monkeypatch.setenv("QUANT_WORKBENCH_DB", str(database))
    app = AppTest.from_file(str(ROOT / "src/quant_brain/ui/workbench.py"), default_timeout=20).run()
    assert not app.exception
    assert any("Could not access the local research journal" in item.value for item in app.error)
    assert len(app.metric) >= 4


def test_dashboard_live_failure_never_substitutes_demo(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    yf = pytest.importorskip("yfinance")
    from streamlit.testing.v1 import AppTest

    class UnavailableTicker:
        def history(self, **kwargs):
            raise RuntimeError("Provider unavailable")

    monkeypatch.setattr(yf, "Ticker", lambda symbol: UnavailableTicker())
    monkeypatch.setenv("QUANT_WORKBENCH_DB", str(tmp_path / "ui.sqlite3"))
    app = AppTest.from_file(str(ROOT / "src/quant_brain/ui/workbench.py"), default_timeout=20).run()
    app.radio(key="price_source").set_value("Yahoo history · optional network").run()
    app.button(key="fetch_history").click().run()
    assert not app.exception
    assert any("Live history unavailable" in item.value for item in app.error)
    assert not app.metric
    assert not any("SYNTHETIC DEMO" in item.value for item in app.warning)
