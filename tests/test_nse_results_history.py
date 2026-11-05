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

import json as _json

import httpx

from quant_brain.core import results_discovery as rd

DOC_A = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_7_28072026181959_iXBRL_WEB.html"
DOC_B = "https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_9_29102025195510_WEB.xml"
NOISE = ["https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_GOVERNANCE_5_27042026180420_iXBRL_WEB.html",
         "https://nsearchives.nseindia.com/corporate/SYNTH_28072026171704_Results.pdf",
         "http://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_8_28072026181959_iXBRL_WEB.html",
         "https://evil.example/corporate/ixbrl/INTEGRATED_FILING_INDAS_6_28072026181959_iXBRL_WEB.html"]
ALL_KEYS = {"QUANT_CUSTOM_SEARCH_URL": "https://search.example.org/api?q={query}&fmt=json", "EXA_API_KEY": "exa-secret", "BRAVE_SEARCH_API_KEY": "brave-secret", "TAVILY_API_KEY": "tvly-secret",
            "SERPER_API_KEY": "serper-secret", "OPENAI_API_KEY": "sk-secret", "OPENROUTER_API_KEY": "or-secret",
            "QUANT_SEARXNG_URL": "http://127.0.0.1:8888"}


def provider_responses(request: httpx.Request) -> httpx.Response:
    """Documented response shapes for every provider, keyed by endpoint."""
    host, urls = request.url.host, [DOC_B, *NOISE]
    if host == "api.exa.ai":
        assert request.headers["x-api-key"] == "exa-secret"
        assert _json.loads(request.content)["includeDomains"] == ["nsearchives.nseindia.com"]
        return httpx.Response(200, json={"results": [{"url": u} for u in urls]})
    if host == "api.search.brave.com":
        assert request.headers["x-subscription-token"] == "brave-secret"
        return httpx.Response(200, json={"web": {"results": [{"url": u} for u in urls]}})
    if host == "api.tavily.com":
        assert request.headers["authorization"] == "Bearer tvly-secret"
        return httpx.Response(200, json={"results": [{"url": u} for u in urls]})
    if host == "google.serper.dev":
        assert request.headers["x-api-key"] == "serper-secret"
        return httpx.Response(200, json={"organic": [{"link": u} for u in urls]})
    if host == "api.openai.com":
        body = _json.loads(request.content)
        assert body["tools"][0] == {"type": "web_search", "filters": {"allowed_domains": ["nsearchives.nseindia.com"]}}
        return httpx.Response(200, json={"output": [
            {"type": "web_search_call", "action": {"sources": [{"url": DOC_B}, {"url": NOISE[0]}]}},
            {"type": "message", "content": [{"type": "output_text", "text": f"Found:\n{DOC_A}",
                                             "annotations": [{"type": "url_citation", "url": DOC_A}]}]}]})
    if host == "openrouter.ai":
        assert _json.loads(request.content)["plugins"][0]["include_domains"] == ["nsearchives.nseindia.com"]
        return httpx.Response(200, json={"choices": [{"message": {"content": f"See {DOC_A}", "annotations": [
            {"type": "url_citation", "url_citation": {"url": DOC_B}}]}}]})
    if host == "127.0.0.1":
        return httpx.Response(200, json={"results": [{"url": u} for u in [DOC_A, *NOISE]]})
    if host == "search.example.org":
        assert request.headers.get("x-custom-key") == "custom-secret" and "fmt=json" in str(request.url)
        return httpx.Response(200, json={"data": {"hits": [{"link": DOC_B}, {"link": NOISE[3]}]}})
    return httpx.Response(404)


@pytest.fixture
def every_provider(monkeypatch):
    for name, value in ALL_KEYS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("QUANT_CUSTOM_SEARCH_HEADER", "X-Custom-Key: custom-secret")
    monkeypatch.delenv("QUANT_SEARCH_PROVIDERS", raising=False)
    monkeypatch.setattr(rd, "SEARXNG_PAUSE_SECONDS", 0)


@pytest.mark.parametrize("provider", rd.PROVIDERS)
def test_each_provider_harness_keeps_only_official_results_documents(every_provider, provider):
    found = rd.find_results_pages("Synthetic Industries Limited", "SYNTH", providers=[provider],
                                  _transport=httpx.MockTransport(provider_responses))
    urls = {c["url"] for c in found["candidates"]}
    assert urls and urls <= {DOC_A, DOC_B}
    stats = found["providers"][0]
    assert stats["provider"] == provider and not stats["errors"]
    assert stats["queries"] == (1 if provider in rd.AGENTIC else 3)


def test_compare_runs_every_selected_provider_and_reports_who_found_what(every_provider):
    found = rd.find_results_pages("Synthetic Industries Limited", "SYNTH", providers=["exa", "searxng"], compare=True,
                                  _transport=httpx.MockTransport(provider_responses))
    by_url = {c["url"]: c["found_by"] for c in found["candidates"]}
    assert by_url == {DOC_B: ["exa"], DOC_A: ["searxng"]}
    assert [p["provider"] for p in found["providers"]] == ["exa", "searxng"]
    # Newest first, from the India-time stamp in the archive name.
    assert found["candidates"][0]["url"] == DOC_A
    assert found["candidates"][0]["filed_at"] == datetime(2026, 7, 28, 12, 49, 59, tzinfo=timezone.utc).isoformat()


def test_provider_errors_are_reported_without_secrets(every_provider):
    def failing(request):
        return httpx.Response(401, json={"error": "bad key"})
    found = rd.find_results_pages("Synthetic Industries Limited", "SYNTH", providers=["openai"],
                                  _transport=httpx.MockTransport(failing))
    errors = found["providers"][0]["errors"]
    assert errors == ["openai search returned HTTP 401"]
    assert "sk-secret" not in _json.dumps(found)


def test_provider_selection_follows_environment(monkeypatch):
    for name in ALL_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("QUANT_SEARCH_PROVIDERS", raising=False)
    assert rd.configured_providers() == []
    monkeypatch.setenv("TAVILY_API_KEY", "x")
    monkeypatch.setenv("QUANT_SEARXNG_URL", "http://127.0.0.1:8888")
    assert rd.configured_providers() == ["tavily", "searxng"]
    monkeypatch.setenv("QUANT_SEARCH_PROVIDERS", "searxng,tavily")
    assert rd.configured_providers() == ["searxng", "tavily"]
    # QUANT_SEARCH_PROVIDERS is an allowlist: a client cannot switch on a provider outside it.
    with pytest.raises(ValueError, match="not enabled by the operator"):
        rd.configured_providers(["exa"])
    monkeypatch.delenv("QUANT_SEARCH_PROVIDERS")
    with pytest.raises(ValueError, match="EXA_API_KEY"):
        rd.configured_providers(["exa"])
    monkeypatch.setenv("QUANT_SEARCH_PROVIDERS", "google")
    with pytest.raises(ValueError, match="QUANT_SEARCH_PROVIDERS"):
        rd.configured_providers()


@pytest.mark.parametrize("url", ["https://search.example", "http://10.0.0.5:8888", "http://user:pw@127.0.0.1:8888"])
def test_searxng_endpoint_must_be_loopback(monkeypatch, url):
    monkeypatch.setenv("QUANT_SEARXNG_URL", url)
    monkeypatch.setattr(rd, "SEARXNG_PAUSE_SECONDS", 0)
    found = rd.find_results_pages("Synthetic Industries Limited", "SYNTH", providers=["searxng"],
                                  _transport=httpx.MockTransport(provider_responses))
    assert found["candidates"] == []
    assert all("loopback" in e for e in found["providers"][0]["errors"])


def test_search_wording_drops_legal_suffix_and_punctuation():
    queries = rd.queries_for("Larsen & Toubro Limited", "LT")
    assert all("Larsen Toubro" in q and '"' not in q and "Limited" not in q for q in queries)


# ----------------------------- history loading -----------------------------


def no_feed(url, **kw):
    raise ValueError("feed unavailable in this test")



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
        _search=lambda provider, q: list(pages), providers=["searxng"], _fetch_feed=no_feed)
    assert len(result["imported"]) == 3
    assert [s["url"] for s in result["skipped"]] == [base.format(4, "27102026181959")]
    assert "issuer name" in result["skipped"][0]["reason"]
    assert result["quarters_on_file"] == [f"{p} (consolidated)" for p in ("2025-07-01..2025-09-30", "2026-04-01..2026-06-30", "2026-07-01..2026-09-30")]
    # Fewer than four quarters: the client is asked to search and import more.
    assert result["client_search"]["next_tool"] == {"tool": "nse_import_results_pages", "entity_id": "IN:SYNTH"}
    # A later call that finds nothing new still reports what is stored, and a
    # backdated call only counts filings that were public at its cutoff.
    again = FilingMonitor(db).load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-01T00:00:00Z",
        _search=lambda provider, q: [], providers=["searxng"], _fetch_feed=no_feed)
    assert again["imported"] == [] and again["quarters_on_file"] == result["quarters_on_file"]
    earlier = FilingMonitor(db).load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-01-01T00:00:00Z",
        _search=lambda provider, q: [], providers=["searxng"], _fetch_feed=no_feed)
    assert earlier["quarters_on_file"] == ["2025-07-01..2025-09-30 (consolidated)"]

    view = CompanyFinancials(db).get_company_financials("owner-a", "IN:SYNTH", "2026-11-01T00:00:00Z")
    revenue = {c["period"]: c for c in view["comparisons"] if c["metric"] == "revenue"}
    assert "calculation" in revenue["qoq"] and "calculation" in revenue["yoy"]
    assert Decimal(revenue["yoy"]["calculation"]["value"]) == Decimal("23.456")

    # Repeating the load is idempotent and other owners see nothing.
    again = FilingMonitor(db).load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-01T00:00:00Z",
        _search=lambda provider, q: list(pages), providers=["searxng"], _fetch_feed=no_feed)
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
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-01T00:00:00Z", _search=lambda provider, q: [url], providers=["searxng"], _fetch_feed=no_feed)
    assert result["imported"] == []
    assert "QUANT_EXCHANGE_FETCH_ENABLED" in result["skipped"][0]["reason"]


FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Integrated Filing- Financials</title>
<item><title>Synthetic Industries Limited</title><link>https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_11_02112026111809_WEB.xml</link><pubDate>02-Nov-2026 23:17:07</pubDate></item>
<item><title>Other Company Ltd</title><link>https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_12_02112026111757_WEB.xml</link><pubDate>02-Nov-2026 23:16:07</pubDate></item>
<item><title>Synthetic Industries Limited</title><link>https://www.nseindia.com/companies-listing/corporate-filings-financial-results</link><pubDate>02-Nov-2026 23:15:00</pubDate></item>
<item><title>Synthetic Industries Limited</title><link>https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_13_02112099111809_WEB.xml</link><pubDate>02-Nov-2099 23:17:07</pubDate></item>
</channel></rss>"""


def test_feed_recorder_indexes_every_issuer_and_lookup_matches_names(tmp_path):
    from quant_brain.core.nse_results_index import NSEResultsIndex

    index = NSEResultsIndex(tmp_path / "db.sqlite3")
    first = index.record("owner-a", _fetch=lambda url, **kw: (FEED.encode(), url))
    assert (first["entries_in_feed"], first["new_entries"]) == (2, 2)  # odd link and future entry dropped
    assert index.record("owner-a", _fetch=lambda url, **kw: (FEED.encode(), url))["new_entries"] == 0
    rows = index.lookup("owner-a", "SYNTHETIC INDUSTRIES LTD")
    assert [r["url"] for r in rows] == ["https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_11_02112026111809_WEB.xml"]
    assert rows[0]["published_at"] == "2026-11-02T17:47:07+00:00"
    assert index.lookup("owner-a", "Other Company Limited") and not index.lookup("owner-b", "Other Company Limited")


def test_history_uses_feed_index_without_any_search_provider(tmp_path, monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor

    for name in ALL_KEYS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("QUANT_EXCHANGE_FETCH_ENABLED", "1")
    attempted = []

    def fetch(url, **kw):
        attempted.append(url)
        if url.endswith("Integrated_Filing_Financials.xml"):
            return FEED.encode(), url
        raise ValueError("synthetic XBRL not supplied")

    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", fetch)
    result = FilingMonitor(tmp_path / "db.sqlite3").load_results_history(
        "owner-a", "IN:SYNTH", "Synthetic Industries Limited", as_of="2026-11-03T00:00:00Z",
        _fetch_feed=lambda url, **kw: (FEED.encode(), url))
    assert result["sources"]["nse_feed_index"]["matches"] == 1
    assert result["sources"]["search"]["providers"] == []
    assert [s["url"] for s in result["skipped"]] == ["https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_11_02112026111809_WEB.xml"]
    assert result["skipped"][0]["found_by"] == ["nse_feed_index"]
    assert "client_search" in result


def test_client_supplied_pages_are_verified_before_import(tmp_path, monkeypatch):
    import base64
    from quant_brain.core.filing_monitor import FilingMonitor

    good = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_3_28102026181959_iXBRL_WEB.html"
    wrong_company = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_4_27102026181959_iXBRL_WEB.html"
    monitor = FilingMonitor(tmp_path / "db.sqlite3")
    result = monitor.import_results_pages("owner-a", "IN:SYNTH", "Synthetic Industries Limited", [
        {"url": good, "content_base64": base64.b64encode(page()).decode()},
        {"url": wrong_company, "content_base64": base64.b64encode(page(name="OTHER INDUSTRIES LIMITED", symbol="OTHER")).decode()},
        {"url": "https://example.com/fake-results.html"},
    ], as_of="2026-11-01T00:00:00Z")
    assert [i["url"] for i in result["imported"]] == [good]
    assert result["imported"][0]["supplied_by_client"] is True
    reasons = {s["url"]: s["reason"] for s in result["skipped"]}
    assert "not an official NSE" in reasons["https://example.com/fake-results.html"]
    assert "issuer name" in reasons[wrong_company]
    with pytest.raises(ValueError, match="1-12 pages"):
        monitor.import_results_pages("owner-a", "IN:SYNTH", "Synthetic Industries Limited", [], as_of="2026-11-01T00:00:00Z")


@pytest.mark.parametrize("template, header, message", [
    ("http://search.example.org/?q={query}", "", "https"),
    ("https://search.example.org/?q=fixed", "", "{query}"),
    ("https://user:pw@search.example.org/?q={query}", "", "credentials"),
    ("https://search.example.org/?q={query}", "no-colon-here", "Header-Name"),
])
def test_custom_search_settings_are_validated(monkeypatch, template, header, message):
    monkeypatch.setenv("QUANT_CUSTOM_SEARCH_URL", template)
    monkeypatch.setenv("QUANT_CUSTOM_SEARCH_HEADER", header)
    found = rd.find_results_pages("Synthetic Industries Limited", "SYNTH", providers=["custom"],
                                  _transport=httpx.MockTransport(provider_responses))
    assert found["candidates"] == [] and all(message in e for e in found["providers"][0]["errors"])


def test_provider_check_script_reports_each_provider(every_provider, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("check", Path(__file__).parents[1] / "scripts/ops/check_search_providers.py")
    check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)
    real = rd.find_results_pages
    monkeypatch.setattr(check.rd, "find_results_pages",
                        lambda *a, **kw: real(*a, **kw, _transport=httpx.MockTransport(provider_responses)))
    assert check.main(["--providers", "exa,custom", "--company", "Synthetic Industries Limited", "--symbol", "SYNTH"]) == 0
    out = capsys.readouterr().out
    assert "2 of 2 provider(s) found official NSE results documents" in out
    assert "secret" not in out


def test_provider_check_script_explains_missing_configuration(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    for name in [*ALL_KEYS, "QUANT_SEARCH_PROVIDERS"]:
        monkeypatch.delenv(name, raising=False)
    spec = importlib.util.spec_from_file_location("check", Path(__file__).parents[1] / "scripts/ops/check_search_providers.py")
    check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)
    assert check.main([]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().out
