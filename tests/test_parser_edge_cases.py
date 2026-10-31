"""Regression tests for sign, decimal and period edge cases in filing extraction.

Every case must produce the intended signed value or no fact; never a wrong value.
"""
import json
import random
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

import quant_brain.core.filing_parser as fp
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.financial_facts import FinancialFact, InsufficientEvidence
from quant_brain.core.symbols import is_crypto_symbol

W = 24
COLS = ["31.12.2025", "30.09.2025", "31.12.2024", "31.12.2025", "31.12.2024", "31.03.2025"]
SIGNS = "-−–—‐‑‒―－﹣⁻₋"


def _row(label, values, width=W):
    return label.ljust(40) + "".join(v.center(width) for v in values)


def interim(cell):
    group = " " * 40 + "Quarter ended".center(W * 3) + "Nine months ended".center(W * 2) + "Year ended".center(W)
    lines = ["Demo Corp", "Consolidated Statement of Profit and Loss", "(INR in crore)", group, _row("", COLS),
             _row("Revenue from operations", ["110", "100", "90", "310", "270", "360"]),
             _row("Profit for the period", [cell, "20", "25", "30", "70", "100"])]
    return {"page": 1, "text": "\n".join(lines), "font_currencies": []}


def annual(cell):
    lines = ["Demo Corp", "Consolidated Statement of Profit and Loss", "For the year ended 31st March, 2025", "INR in crore",
             "Notes".ljust(42) + "2024-25".center(20) + "2023-24".center(20),
             "Revenue from Operations".ljust(42) + "120".center(20) + "100".center(20),
             "Profit for the year".ljust(42) + cell.center(20) + "30".center(20)]
    return {"page": 1, "text": "\n".join(lines), "font_currencies": []}


def _profit(monkeypatch, page, pick):
    monkeypatch.setattr(fp, "_pdf_pages", lambda *_a: [page])
    try:
        out = fp.parse_filing(b"%PDF-synthetic", market="IN", entity_id="IN:DEMO", entity_name="Demo Corp")
    except InsufficientEvidence:
        return None
    hits = [f for f in out.facts if f.metric == "net_income" and pick(f)]
    return hits[0].value if hits else None


def both(monkeypatch, cell):
    return (_profit(monkeypatch, interim(cell), lambda f: str(f.period_start) == "2025-10-01"),
            _profit(monkeypatch, annual(cell), lambda f: f.period_end.year == 2025))


@pytest.mark.parametrize("cell,want", [
    ("10", "10"), ("(10)", "-10"), ("-10", "-10"), ("−10", "-10"), ("－10", "-10"), ("﹣10", "-10"),
    ("$ (10)", "-10"), ("₹10", "10"), ("Rs.1,234", "1234"), ("1,23,456", "123456"), ("(1,23,456)", "-123456"),
    ("0.52", "0.52"), ("$.52", "0.52"), ("(0.52)", "-0.52"), ("( 10 )", "-10"), ("12.5*", "12.5"),
])
def test_clear_cells_parse_exactly(monkeypatch, cell, want):
    assert both(monkeypatch, cell) == (Decimal(want), Decimal(want))


@pytest.mark.parametrize("cell", [
    "10 )", "10   )", "($ 10 )", "(₹ 10 )", "(* 10 )", "( 10", "10)", "(10", "10–", "10 -", "- 10", "−   10",
    "-(10)", "(-10)", "₹ .52   )",
])
def test_split_or_ambiguous_signs_are_refused(monkeypatch, cell):
    assert both(monkeypatch, cell) == (None, None)


def test_random_cells_never_yield_wrong_values(monkeypatch):
    nums = [("10", "10"), ("1,234", "1234"), ("1,23,456", "123456"), ("12.5", "12.5"), (".52", "0.52"), ("7", "7")]
    rng = random.Random(20261030)
    for _ in range(150):
        num, mag = rng.choice(nums)
        cur, sign = rng.choice(["", "₹", "$", "₹ ", "$ ", "Rs."]), rng.choice(SIGNS)
        s1, s2 = " " * rng.choice([0, 1, 2, 3]), " " * rng.choice([0, 1, 3])
        cell, polarity = rng.choice([
            (f"{cur}{num}", 1), (f"{sign}{s1}{num}", -1), (f"({s1}{num}{s2})", -1), (f"{cur}({num})", -1),
            (f"({cur}{s1}{num}{s2})", -1), (f"{num}{s1})", -1), (f"({s1}{num}", -1), (f"{num}{s1}{sign}", -1),
            (f"({sign}{num})", -1), (f"{cur}{s1}{num}{s2})", -1)])
        for got in both(monkeypatch, cell):
            assert got is None or got == Decimal(mag) * polarity, (cell, got)


def test_leading_dot_eps_is_not_scaled_up(monkeypatch):
    lines = ["Demo Corp", "Consolidated Statements of Income", "For the year ended June 30, 2025", "In USD millions",
             "".ljust(42) + "2024-25".center(20) + "2023-24".center(20),
             "Revenue from operations".ljust(42) + "120".center(20) + "100".center(20),
             "Earnings per share".ljust(42),
             "Basic".ljust(42) + "$ .52".center(20) + "$ .48".center(20)]
    monkeypatch.setattr(fp, "_pdf_pages", lambda *_a: [{"page": 1, "text": "\n".join(lines), "font_currencies": []}])
    out = fp.parse_filing(b"%PDF-synthetic", market="US", entity_id="US:0000000001", entity_name="Demo Corp")
    assert sorted(f.value for f in out.facts if f.metric == "basic_eps") == [Decimal("0.48"), Decimal("0.52")]


def test_tokenizer_does_not_split_dotted_numbers():
    assert [m.group() for m in fp._NUMBER.finditer("1.5.2")] == []
    assert [m.group() for m in fp._NUMBER.finditer("Rs.52")] == ["52"]


@pytest.mark.parametrize("shift", [-2, -1, 0, 1, 2])
@pytest.mark.parametrize("ytd", ["Year to date", "YTD", "Cumulative", "Period to date"])
def test_year_to_date_column_is_never_saved_as_a_quarter(monkeypatch, shift, ytd):
    width, label = 32, 40
    heads = ["3 months ended", "Preceding quarter ended", "Corresponding 3 months ended", ytd, "Nine months ended", "12 months ended"]
    ends = ["31.12.2026", "30.09.2026", "31.12.2025", "31.12.2026", "31.12.2025", "31.03.2026"]
    values = ["110", "100", "90", "321", "270", "400"]
    lines = ["Demo Corp Limited", "Statement of Unaudited Consolidated Financial Results", "(₹ in crore)",
             " " * label + "".join(h.center(width) for h in heads),
             " " * (label + shift) + "".join(d.center(width) for d in ends),
             "Revenue from operations".ljust(label) + "".join(v.center(width) for v in values)]
    monkeypatch.setattr(fp, "_pdf_pages", lambda *_a: [{"page": 1, "text": "\n".join(lines), "font_currencies": []}])
    try:
        out = fp.parse_filing(b"%PDF-synthetic", market="IN", entity_id="IN:DEMO", entity_name="Demo Corp Limited")
    except InsufficientEvidence as exc:
        assert "interim" in exc.message
        return
    assert all(f.value != Decimal(321) for f in out.facts)


def _fact(fid, raw, value):
    return FinancialFact(
        id=fid, entity_id="IN:DEMO", metric="net_income", metric_definition="profit for the period", value=value,
        scale="crore", kind="monetary", currency="INR", raw_value=raw, raw_unit="INR crore", period_start=date(2025, 4, 1),
        period_end=date(2026, 3, 31), period_type="duration", fiscal_convention="annual_03_31", fiscal_year=2026,
        basis="consolidated", available_at=datetime(2026, 5, 1, tzinfo=timezone.utc), source_id="snap",
        source_locator="pdf:page=1;line=7;column=2025-26", extraction_status="unverified")


def test_validator_accepts_leading_dot_and_rejects_unicode_minus_mismatch():
    assert _fact("f1", ".52", Decimal("0.52")).value == Decimal("0.52")
    assert _fact("f2", "－10", Decimal(-10)).value == Decimal(-10)
    with pytest.raises(ValueError):
        _fact("f3", "－10", Decimal(10))
    with pytest.raises(ValueError):
        _fact("f4", ".52", Decimal(52))


def test_invalid_legacy_facts_can_be_listed_and_quarantined(tmp_path):
    db = tmp_path / "facts.sqlite"
    store = FactStore(db)
    store.add_fact("owner-a", _fact("fact-good", "10", Decimal(10)))
    store.add_fact("owner-a", _fact("fact-legacy", "10", Decimal(10)))
    store.add_fact("owner-b", _fact("fact-other", "10", Decimal(10)))
    with sqlite3.connect(db) as connection:  # as an older parser stored '( 10)' with a positive value
        payload = json.loads(connection.execute("SELECT payload FROM facts WHERE id='fact-legacy'").fetchone()[0])
        payload["raw_value"] = "( 10)"
        connection.execute("UPDATE facts SET payload=? WHERE id='fact-legacy'", (json.dumps(payload),))
    with pytest.raises(FactStoreError, match="check-facts"):
        store.list_facts("owner-a")
    assert [row["id"] for row in store.invalid_facts("owner-a")] == ["fact-legacy"]
    assert store.quarantine_invalid_facts("owner-a") == ["fact-legacy"]
    assert [f.id for f in store.list_facts("owner-a")] == ["fact-good"]
    assert [f.id for f in store.list_facts("owner-b")] == ["fact-other"]
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT id FROM facts_quarantine").fetchall() == [("fact-legacy",)]


def test_fact_maintenance_cli(tmp_path):
    from scripts.ops.manage_research import fact_maintenance
    db = tmp_path / "facts.sqlite"
    FactStore(db).add_fact("owner-a", _fact("fact-good", "10", Decimal(10)))
    assert fact_maintenance(db, "owner-a", "check-facts") == {"invalid_facts": []}
    assert fact_maintenance(db, "owner-a", "quarantine-facts") == {"quarantined": []}
    with pytest.raises(ValueError):
        fact_maintenance(tmp_path / "missing.sqlite", "owner-a", "check-facts")


@pytest.mark.parametrize("symbol", ["BTC=F", "ETH=F", "MBT=F", "BTCUSD=X", "BTC-PERP", "BTCUSDT.P", "BTC-USDT-SWAP",
                                    "BINANCE:BTCUSDT", "X:BTCUSD", "btc-usd"])
def test_crypto_variants_are_detected(symbol):
    assert is_crypto_symbol(symbol)


@pytest.mark.parametrize("symbol", ["ES=F", "GC=F", "EURUSD=X", "INR=X", "AAPL", "RELIANCE.NS", "LINK", "SOL", "COIN", "BRK.B"])
def test_equities_futures_and_fx_are_not_crypto(symbol):
    assert not is_crypto_symbol(symbol)


def test_chart_company_ticker_is_guarded(monkeypatch):
    import quant_brain.mcp.server as server
    import quant_brain.tools.intelligence.plotly_dashboard as dashboard
    monkeypatch.setattr(dashboard, "build_chart_pack", lambda **_: pytest.fail("crypto company_ticker reached data fetch"), raising=False)
    monkeypatch.setattr(server, "build_chart_pack", lambda **_: pytest.fail("crypto company_ticker reached data fetch"))
    for tool in (server.generate_chart_pack, server.generate_charts, server.plot_charts):
        assert tool(["AAPL", "MSFT"], company_ticker="BTC-USD")["code"] == "unsupported_asset_class"


def test_alert_check_skips_crypto_alerts_saved_before_the_guard(monkeypatch):
    import quant_brain.tools.trading.alerts as alerts
    active = [{"id": 1, "ticker": "BTC-USD", "direction": "above", "level": 1.0, "note": None},
              {"id": 2, "ticker": "AAPL", "direction": "above", "level": 1000.0, "note": None}]
    fetched = []
    monkeypatch.setattr(alerts, "_fetch_alerts", lambda owner, active_only=True: list(active))
    monkeypatch.setattr(alerts, "get_quotes", lambda tickers: fetched.extend(tickers) or {"quotes": {"AAPL": {"last_price": 200.0}}, "as_of": "t"})
    result = alerts._do_check("owner-a")
    assert fetched == ["AAPL"]
    assert result["unsupported"] == [{"alert_id": 1, "ticker": "BTC-USD", "code": "unsupported_asset_class"}]
    assert result["still_watching"] == 2 and result["triggered"] == []
    assert [item["alert_id"] for item in result["unevaluated"]] == [2]
