"""NSE rendered results pages and search-based history loading (synthetic pages, no network)."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from quant_brain.core.financial_facts import InsufficientEvidence, ProviderUnavailable
from quant_brain.core.filing_parser import parse_filing
from quant_brain.core.results_discovery import find_results_pages

NAME = "SYNTHETIC INDUSTRIES LIMITED"


def page(*, name=NAME, symbol="SYNTH", currency="INR", rounding="Lakhs", amount_heading="Amount in (Lakhs)",
         basis="Consolidated", periods=(("01-07-2026", "30-09-2026"), ("01-04-2026", "30-09-2026")),
         revenue=("1,23,456.00", "2,40,000.00"), profit=("(4,500.00)", "9,000.00"),
         basic=("1.25", "2.50"), diluted=("1.24", "2.49")):
    """A synthetic page following NSE's Integrated Filing (Ind AS) template."""
    def row(label, values, prefix=""):
        cells = (f"<th>{prefix}</th>" if prefix else "") + f"<th>{label}</th>" + "".join(f"<td>{v}</td>" for v in values)
        return f"<tr>{cells}</tr>"
    info = [("NSE Symbol", symbol), ("Name of company", name), ("Description of presentation currency", currency),
            ("Level of rounding used in financial results", rounding), ("Reporting Type", "Quarterly"),
            ("Nature of report standalone or consolidated", basis)]
    general = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in info if v is not None)
    heading = f"<h3>{amount_heading}</h3>" if amount_heading else ""
    results = "".join([
        "<tr><th>Particulars</th><th>3 months/ 6 months ended</th><th>Year to date</th></tr>",
        row("Date of start of reporting period", [p[0] for p in periods], "A"),
        row("Date of end of reporting period", [p[1] for p in periods], "B"),
        row("Nature of report standalone or consolidated", [basis] * len(periods), "D"),
        row("Revenue from operations", revenue),
        row("Total profit (loss) for period", profit, "16"),
        row("Basic earnings (loss) per share from continuing and discontinued operations", basic),
        row("Diluted earnings (loss) per share from continuing and discontinued operations", diluted),
    ])
    return (
        "<!DOCTYPE html><html><head><title>IndAS Details</title><style>td{}</style></head><body>"
        "<h1>Integrated Filing — IndAS</h1><h3>General information about company</h3>"
        f"<table>{general}</table><h3>Financial Results Ind-AS</h3>{heading}<table>{results}</table>"
        "<h3>Other Comprehensive Income</h3><h3>Amount in (Lakhs)</h3><table>"
        + row("Revenue from operations", ("9", "9")) + "</table></body></html>"
    ).encode()


URL = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_1_28102026181959_iXBRL_WEB.html"


def parse(body, **kw):
    return parse_filing(body, market="IN", entity_id=kw.pop("entity_id", "IN:SYNTH"),
                        entity_name=kw.pop("entity_name", "Synthetic Industries Limited"), source_url=URL,
                        available_at="2026-10-28T12:49:59Z", source_kind="official_https_download", **kw)


def facts_by(result):
    return {(f.metric, f.period_start, f.period_end): f for f in result.facts}


def test_quarter_and_year_to_date_columns_are_extracted_with_page_units():
    result = parse(page())
    assert result.parser == "nse_results_page"
    facts = facts_by(result)
    q, ytd = (date(2026, 7, 1), date(2026, 9, 30)), (date(2026, 4, 1), date(2026, 9, 30))
    revenue = facts[("revenue", *q)]
    assert (revenue.value, revenue.scale, revenue.raw_value, revenue.basis) == (Decimal("123456.00"), "lakh", "1,23,456.00", "consolidated")
    assert revenue.metric_definition == "Ind-AS RevenueFromOperations"  # comparable with XBRL imports
    assert facts[("revenue", *ytd)].value == Decimal("240000.00")
    assert facts[("net_income", *q)].value == Decimal("-4500.00")  # parentheses are negative
    eps = facts[("basic_eps", *q)]
    assert (eps.value, eps.scale, eps.kind) == (Decimal("1.25"), "ones", "per_share")
    assert len(result.facts) == 8
    # The Other Comprehensive Income table's rows are never read as results.
    assert all(f.value != Decimal("9") for f in result.facts)


def test_first_quarter_duplicate_columns_are_stored_once():
    result = parse(page(periods=(("01-04-2026", "30-06-2026"),) * 2, revenue=("100.00", "100.00"),
                        profit=("10.00", "10.00"), basic=("1", "1"), diluted=("1", "1")))
    assert len(result.facts) == 4


def test_actuals_pages_use_ones_and_blank_rows_are_skipped_not_guessed():
    result = parse(page(currency="INR (in Actuals)", rounding=None, amount_heading=None,
                        periods=(("01-Jan-2025", "31-Mar-2025"), ("2024-04-01", "2025-03-31")),
                        revenue=("743922800000", "2557344500000"), profit=(), basic=("39.98", "109.36")))
    facts = facts_by(result)
    assert facts[("revenue", date(2025, 1, 1), date(2025, 3, 31))].scale == "ones"
    assert not any(f.metric == "net_income" for f in result.facts)
    assert any("net_income" in w and "not extracted" in w for w in result.warnings)


@pytest.mark.parametrize("kwargs, message", [
    ({"name": "OTHER INDUSTRIES LIMITED"}, "issuer name"),
    ({"symbol": "OTHER"}, "symbol"),
    ({"currency": "USD"}, "currency"),
    ({"rounding": "Crores"}, "unit"),  # conflicts with the Lakhs heading
    ({"rounding": None, "amount_heading": None}, "unit"),
    ({"periods": (("01-07-2026", "15-08-2026"), ("01-04-2026", "30-09-2026"))}, "reporting period"),
    ({"revenue": ("1,23,456.00", "(-5)")}, "ambiguous numeric"),
])
def test_ambiguous_or_mismatched_pages_are_refused(kwargs, message):
    with pytest.raises(InsufficientEvidence, match=message):
        parse(page(**kwargs))


def test_requested_basis_must_match_page_basis():
    with pytest.raises(InsufficientEvidence, match="standalone"):
        parse(page(), basis="standalone")


# ----------------------------- discovery -----------------------------


def test_discovery_keeps_exact_results_pages_newest_first():
    hits = [
        "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_9_29102025195510_iXBRL_WEB.html",
        "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_7_28072026181959_iXBRL_WEB.html",
        "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_GOVERNANCE_5_27042026180420_iXBRL_WEB.html",
        "https://nsearchives.nseindia.com/corporate/SYNTH_28072026171704_Results.pdf",
        "http://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_8_28072026181959_iXBRL_WEB.html",
        "https://evil.example/corporate/ixbrl/INTEGRATED_FILING_INDAS_6_28072026181959_iXBRL_WEB.html",
    ]
    found = find_results_pages("Synthetic Industries Limited", "SYNTH", search=lambda q: hits)
    urls = [c["url"] for c in found["candidates"]]
    assert urls == [hits[1], hits[0]]
    # File-name timestamps are India time.
    assert found["candidates"][0]["filed_at"] == datetime(2026, 7, 28, 12, 49, 59, tzinfo=timezone.utc).isoformat()
    assert found["coverage"] == "search_engine_index_only"


def test_discovery_tolerates_some_failed_queries_but_not_all():
    calls = []

    def flaky(query):
        calls.append(query)
        if len(calls) == 1:
            raise TimeoutError("slow engine")
        return []

    assert find_results_pages("Synthetic Industries Limited", "SYNTH", search=flaky)["search_failures"]
    with pytest.raises(ProviderUnavailable, match="every results-history search failed"):
        find_results_pages("Synthetic Industries Limited", "SYNTH", search=lambda q: (_ for _ in ()).throw(OSError("down")))


@pytest.mark.parametrize("url", ["https://search.example", "http://10.0.0.5:8888", "http://user:pw@127.0.0.1:8888"])
def test_search_endpoint_must_be_loopback(monkeypatch, url):
    monkeypatch.setenv("QUANT_SEARXNG_URL", url)
    with pytest.raises(ValueError, match="loopback"):
        find_results_pages("Synthetic Industries Limited", "SYNTH")


def test_missing_search_configuration_is_explicit(monkeypatch):
    monkeypatch.delenv("QUANT_SEARXNG_URL", raising=False)
    with pytest.raises(ProviderUnavailable, match="QUANT_SEARXNG_URL"):
        find_results_pages("Synthetic Industries Limited", "SYNTH")


# ----------------------------- history loading -----------------------------


def test_history_imports_matching_pages_skips_others_and_enables_comparisons(tmp_path, monkeypatch):
    from quant_brain.core.company_financials import CompanyFinancials
    from quant_brain.core.filing_monitor import FilingMonitor

    base = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_{}_{}_iXBRL_WEB.html"
    pages = {
        base.format(3, "28102026181959"): page(),
        base.format(2, "28072026181959"): page(periods=(("01-04-2026", "30-06-2026"),) * 2, revenue=("1,00,000.00",) * 2,
                                               profit=("5,000.00",) * 2, basic=("1",) * 2, diluted=("1",) * 2),
        base.format(1, "29102025181959"): page(periods=(("01-07-2025", "30-09-2025"), ("01-04-2025", "30-09-2025")),
                                               revenue=("1,00,000.00", "1,90,000.00")),
        base.format(4, "27102026181959"): page(name="OTHER INDUSTRIES LIMITED", symbol="OTHER"),
    }
    monkeypatch.setenv("QUANT_EXCHANGE_FETCH_ENABLED", "1")
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result",
                        lambda url, **kw: (pages[url], url))
    db = tmp_path / "research.sqlite3"
    result = FilingMonitor(db).load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-01T00:00:00Z",
        _search=lambda q: list(pages))
    assert len(result["imported"]) == 3
    assert [s["url"] for s in result["skipped"]] == [base.format(4, "27102026181959")]
    assert "issuer name" in result["skipped"][0]["reason"]
    assert result["quarters_on_file"] == ["2025-07-01..2025-09-30", "2026-04-01..2026-06-30", "2026-07-01..2026-09-30"]

    view = CompanyFinancials(db).get_company_financials("owner-a", "IN:SYNTH", "2026-11-01T00:00:00Z")
    revenue = {c["period"]: c for c in view["comparisons"] if c["metric"] == "revenue"}
    assert "calculation" in revenue["qoq"] and "calculation" in revenue["yoy"]
    assert Decimal(revenue["yoy"]["calculation"]["value"]) == Decimal("23.456")

    # Repeating the load is idempotent and other owners see nothing.
    again = FilingMonitor(db).load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-01T00:00:00Z",
        _search=lambda q: list(pages))
    assert all(item["duplicate"] for item in again["imported"])
    assert CompanyFinancials(db).get_company_financials("owner-b", "IN:SYNTH", "2026-11-01T00:00:00Z")["rows"] == []


def test_history_respects_the_exchange_download_switch(tmp_path, monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor

    monkeypatch.delenv("QUANT_EXCHANGE_FETCH_ENABLED", raising=False)
    # The real downloader must refuse before any network lookup.
    monkeypatch.setattr("quant_brain.core.filing_fetch.public_addresses",
                        lambda host: pytest.fail("network attempted without permission"))
    url = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_3_28102026181959_iXBRL_WEB.html"
    result = FilingMonitor(tmp_path / "db.sqlite3").load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-01T00:00:00Z", _search=lambda q: [url])
    assert result["imported"] == []
    assert "QUANT_EXCHANGE_FETCH_ENABLED" in result["skipped"][0]["reason"]
