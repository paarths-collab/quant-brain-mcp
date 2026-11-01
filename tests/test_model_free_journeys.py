"""Synthetic MCP acceptance journeys. Network fixtures are not live-source evidence."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot
from quant_brain.core.http_security import authenticated_owner
from quant_brain.core.market_identity import ListingStore

AS_OF = "2025-06-01T00:00:00Z"


@pytest.fixture(params=[("nse", "IN:SYNTH", "IN:PEER", "NSE", "INR"),
                        ("us", "US:0000000101", "US:0000000202", "NYSE", "USD")],
                ids=["NSE", "US"])
def journey(request, tmp_path, monkeypatch):
    from quant_brain.core import fact_runtime, thesis_runtime
    prefix, entity, peer, exchange, currency = request.param
    store = FactStore(tmp_path / "synthetic.sqlite")
    monkeypatch.delenv("QUANT_READ_ONLY", raising=False)
    monkeypatch.setattr(thesis_runtime, "get_thesis_service", lambda: SimpleNamespace(store=store))
    monkeypatch.setattr(fact_runtime, "get_fact_service", lambda: FactService(store))
    listings = ListingStore(store.path)
    for owner in ("alice", "bob"):
        for issuer, symbol in ((entity, "SYNTH"), (peer, "PEER")):
            listings.put(owner, {"listing_id": f"{exchange}:{symbol}", "entity_id": issuer,
                "market": prefix.upper() if prefix == "us" else "NSE", "country": "US" if prefix == "us" else "IN",
                "exchange": exchange, "symbol": symbol, "security_type": "EQUITY", "security_id": None,
                "identity_status": "resolved", "provider_symbols": {"yahoo": symbol + (".NS" if prefix == "nse" else "")},
                "currency": currency, "source_url": "https://example.com/synthetic-directory",
                "retrieved_at": datetime.now(timezone.utc).isoformat()})
    return SimpleNamespace(prefix=prefix, entity=entity, peer=peer, currency=currency, store=store,
                           listings=listings, exchange=exchange)


def record(j, fid, start, end, value, *, entity=None, owner="alice", currency=None,
           basis="consolidated", metric="revenue", available="2025-03-01T00:00:00Z",
           published="2025-03-01T00:00:00Z", definition="synthetic reported revenue", vintage="synthetic-vintage"):
    snapshot = SourceSnapshot(id="source-" + fid, provider="synthetic_fixture", document_id=vintage,
                              url="https://example.com/synthetic-results", retrieved_at=AS_OF,
                              published_at=published)
    fact = FinancialFact(id=fid, entity_id=entity or j.entity, metric=metric, metric_definition=definition,
                         value=value, scale="ones", kind="monetary", currency=currency or j.currency,
                         raw_value=value, raw_unit=currency or j.currency, period_start=start, period_end=end,
                         fiscal_convention="calendar_annual", basis=basis, available_at=available,
                         source_id=snapshot.id, source_locator=f"synthetic table/{fid}")
    j.store.add_batch(owner, snapshots=[snapshot], facts=[fact])
    return fact


def call(j, suffix, *, owner="alice", **kwargs):
    """Use installed FastMCP registration, schema validation, guards and dispatch."""
    from quant_brain.mcp.server import mcp
    token = authenticated_owner.set(owner)
    try:
        result = asyncio.run(mcp.call_tool(j.prefix + "_" + suffix, kwargs))
    finally:
        authenticated_owner.reset(token)
    # FastMCP versions return either content or (content, structured result).
    content = result[0] if isinstance(result, tuple) else result
    return json.loads(next(item.text for item in content if item.type == "text"))


def ready(j, operation="company_review", metrics=None, **kwargs):
    return call(j, "get_readiness", entity_id=j.entity, operation=operation,
                metrics=metrics or ["revenue"], as_of=kwargs.pop("as_of", AS_OF), **kwargs)


@pytest.fixture
def mocked_official_directory(journey, monkeypatch):
    """Clearly separate deterministic source fixtures from any opt-in live probe."""
    j = journey
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
    monkeypatch.setenv("QUANT_SEC_USER_AGENT", "Synthetic Tests test@example.invalid")
    if j.prefix == "nse":
        body = (b"SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\n"
                b"SYNTH,Synthetic Company Limited,EQ,\nPEER,Synthetic Peer Limited,EQ,\n")
    else:
        body = json.dumps({"fields": ["cik", "name", "ticker", "exchange"],
                           "data": [[101, "Synthetic Company Inc", "SYNTH", "NYSE"],
                                    [202, "Synthetic Peer Inc", "PEER", "NYSE"]]}).encode()
        monkeypatch.setattr("quant_brain.markets.us._yahoo_metadata", lambda symbol: {
            "symbol": symbol, "quoteType": "EQUITY", "exchange": "NYQ", "currency": "USD"})
    fetches = []
    def fetch(url, **kwargs):
        fetches.append(url)
        return body, url
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fetch)
    if j.prefix == "nse":
        def metadata(symbol):
            fetches.append("synthetic_yahoo_metadata")
            return {"symbol": symbol, "quoteType": "EQUITY", "exchange": "NSI", "currency": "INR"}
        monkeypatch.setattr("quant_brain.markets.nse._yahoo_metadata", metadata)
    return fetches


def test_company_review_starts_with_market_bound_search_and_exact_resolution(journey, mocked_official_directory):
    j = journey
    search = call(j, "search_companies", query="SYNTH")
    assert search["status"] in {"complete", "partial"}  # US eligibility needs corroboration at resolve.
    assert f"{j.exchange}:SYNTH" in {listing["listing_id"] for listing in search["result"]["listings"]}
    resolved = call(j, "resolve_company", query=f"{j.exchange}:SYNTH", **({"refresh": True} if j.prefix == "nse" else {}))
    assert resolved["status"] == "complete"
    assert resolved["result"]["listing"]["entity_id"] == j.entity
    assert mocked_official_directory  # explicitly synthetic network boundary exercised
    assert ready(j)["result"]["ready"] is False  # directory coverage is not financial readiness


def test_company_review_discovery_import_financials_and_evidence(journey):
    j = journey
    before = ready(j)
    assert before["status"] != "complete" and before["result"]["ready"] is False
    discovery = call(j, "discover_company_filings", entity_id=j.entity)
    assert discovery["error"]["code"] == "configuration_required"
    assert any(action["tool"] == "configure_filing_feed" for action in discovery["next_actions"])
    # Explicit reviewed evidence ingestion is a supported alternative to feed sync.
    record(j, "prior", "2023-01-01", "2023-12-31", "100")
    record(j, "current", "2024-01-01", "2024-12-31", "120")
    coverage = ready(j, metrics=["revenue"], currency=j.currency)
    assert coverage["status"] == "complete" and coverage["result"]["ready"] is True
    growth = coverage["result"]["usable"][0]
    assert Decimal(growth["calculation"]["value"]) == Decimal("20")  # (120 - 100) / 100 * 100
    assert {growth["previous"]["fact"]["id"], growth["current"]["fact"]["id"]} == {"prior", "current"}
    view = call(j, "get_company_financials", entity_id=j.entity, as_of=AS_OF, currency=j.currency)
    assert view["market"] == ("NSE" if j.prefix == "nse" else "US")
    rows = {row["fact"]["id"]: row for row in view["result"]["rows"]}
    assert rows["current"]["normalized_value"] == "120"
    assert rows["current"]["fact"]["source_locator"] == "synthetic table/current"
    assert rows["current"]["snapshot"]["provider"] == "synthetic_fixture"
    assert rows["current"]["fact"]["currency"] == j.currency


def test_company_review_missing_prior_is_not_ready(journey):
    record(journey, "current-only", "2024-01-01", "2024-12-31", "120")
    out = ready(journey)
    assert out["result"]["ready"] is False
    assert out["status"] != "complete"
    assert out["result"]["missing"]


def test_peer_journey_preserves_missing_cells_and_references(journey):
    j = journey
    record(j, "revenue", "2024-01-01", "2024-12-31", "120")
    assert ready(j, "peer_comparison")["result"]["ready"] is True
    missing = call(j, "get_readiness", entity_id=j.peer, operation="peer_comparison",
                   metrics=["revenue"], as_of=AS_OF)
    assert missing["result"]["ready"] is False
    out = call(j, "compare_peers", entity_ids=[j.entity, j.peer], metrics=["revenue"], as_of=AS_OF)
    assert out["status"] == "partial"
    first, second = out["result"]["rows"]
    assert first["metrics"][0]["source_fact_ids"] == ["revenue"]
    assert second["entity_id"] == j.peer
    assert second["metrics"][0]["status"] == "unknown"
    assert second["metrics"][0]["value"] is None


@pytest.mark.parametrize("mismatch", ["currency", "period", "definition"])
def test_peer_comparison_does_not_claim_complete_for_incompatible_cells(journey, mismatch):
    j = journey
    record(j, "one", "2024-01-01", "2024-12-31", "120")
    record(j, "two", "2023-01-01" if mismatch == "period" else "2024-01-01",
           "2023-12-31" if mismatch == "period" else "2024-12-31", "100", entity=j.peer,
           currency=("EUR" if mismatch == "currency" else j.currency),
           definition=("synthetic adjusted revenue" if mismatch == "definition" else "synthetic reported revenue"))
    out = call(j, "compare_peers", entity_ids=[j.entity, j.peer], metrics=["revenue"], as_of=AS_OF)
    assert out["status"] in {"partial", "unavailable"}
    assert out["unknowns"] or out["result"].get("warnings")


def test_earnings_changes_use_yoy_not_sequential_quarters(journey):
    j = journey
    record(j, "old-quarter", "2023-04-01", "2023-06-30", "100")
    record(j, "last-quarter", "2024-01-01", "2024-03-31", "80")
    record(j, "new-quarter", "2024-04-01", "2024-06-30", "120")
    out = ready(j, "earnings_changes", period="quarterly")
    assert out["result"]["ready"] is True
    usable = out["result"]["usable"][0]
    assert usable["comparison"] == "year_over_year"
    assert usable["previous"]["fact"]["id"] == "old-quarter"
    assert Decimal(usable["calculation"]["value"]) == Decimal("20")
    assert usable["calculation"]["equation_version"]


def test_ytd_is_not_a_quarter_without_compatible_prior_cumulative(journey):
    record(journey, "h1", "2024-01-01", "2024-06-30", "220")
    out = ready(journey, "earnings_changes", period="quarterly")
    assert out["result"]["ready"] is False and out["result"]["missing"]


def test_quarterly_earnings_can_derive_h1_minus_q1_with_input_refs(journey):
    j = journey
    for year, q1, h1 in ((2023, "40", "140"), (2024, "80", "200")):
        record(j, f"q1-{year}", f"{year}-01-01", f"{year}-03-31", q1)
        record(j, f"h1-{year}", f"{year}-01-01", f"{year}-06-30", h1)
    out = ready(j, "earnings_changes", period="quarterly")
    assert out["result"]["ready"] is True
    usable = out["result"]["usable"][0]
    assert usable["current"]["normalized_value"] == "120"
    assert usable["previous"]["normalized_value"] == "100"
    assert set(usable["current"]["source_fact_ids"]) == {"q1-2024", "h1-2024"}
    assert Decimal(usable["calculation"]["value"]) == Decimal("20")


@pytest.mark.parametrize("late_field", ["available", "published"])
def test_historical_cutoff_excludes_later_evidence(journey, late_field):
    j = journey
    record(j, "prior", "2023-01-01", "2023-12-31", "100", available="2024-03-01T00:00:00Z", published="2024-03-01T00:00:00Z")
    record(j, "future-publication", "2024-01-01", "2024-12-31", "120", **{late_field: "2025-05-01T00:00:00Z"})
    out = ready(j, "earnings_changes", as_of="2025-04-01T00:00:00Z")
    assert out["result"]["ready"] is False
    financials = call(j, "get_company_financials", entity_id=j.entity, as_of="2025-04-01T00:00:00Z")
    assert all(row["fact"]["id"] != "future-publication" for row in financials["result"]["rows"])


def test_listing_and_fact_owner_partitions_never_supply_another_owners_readiness(journey):
    j = journey
    record(j, "same-local-id", "2024-01-01", "2024-12-31", "120")
    record(j, "same-local-id", "2024-01-01", "2024-12-31", "999", owner="bob")
    for owner, expected in (("alice", "120"), ("bob", "999")):
        result = call(j, "get_company_financials", owner=owner, entity_id=j.entity, as_of=AS_OF)
        assert result["result"]["rows"][0]["normalized_value"] == expected
    assert j.listings.get("charlie", f"{j.exchange}:SYNTH") is None
    refused = call(j, "get_company_financials", owner="charlie", entity_id=j.entity, as_of=AS_OF)
    assert "error" in refused and refused.get("result") is None


def test_requested_basis_and_currency_do_not_silently_fall_back(journey):
    j = journey
    record(j, "standalone", "2024-01-01", "2024-12-31", "120", basis="standalone", currency="EUR")
    out = ready(j, "peer_comparison", basis="consolidated", currency=j.currency)
    assert out["result"]["ready"] is False
    matching = ready(j, "peer_comparison", basis="standalone", currency="EUR")
    assert matching["result"]["ready"] is True
    assert matching["result"]["usable"][0]["value"] == "120"


def test_ratio_peer_readiness_and_bounded_company_review_are_explicit(journey):
    j = journey
    record(j, "revenue", "2024-01-01", "2024-12-31", "120")
    record(j, "income", "2024-01-01", "2024-12-31", "24", metric="net_income", definition="synthetic reported income")
    peers = ready(j, "peer_comparison", metrics=["net_margin"])
    assert peers["result"]["ready"] is True
    assert Decimal(peers["result"]["usable"][0]["value"]) == Decimal("20")
    assert set(peers["result"]["usable"][0]["source_fact_ids"]) == {"revenue", "income"}
    review = ready(j, "company_review", metrics=["net_margin"])
    assert review["result"]["ready"] is False
    assert review["result"]["missing"] and review["next_actions"]


def test_ttm_uses_four_contiguous_quarters_and_keeps_gap_unknown(journey):
    j = journey
    dates = [("01-01", "03-31", "10"), ("04-01", "06-30", "20"),
             ("07-01", "09-30", "30"), ("10-01", "12-31", "40")]
    for i, (start, end, value) in enumerate(dates):
        record(j, f"quarter-{i}", "2024-" + start, "2024-" + end, value)
        if i != 2:
            record(j, f"gapped-{i}", "2024-" + start, "2024-" + end, value, entity=j.peer)
    result = call(j, "compare_peers", entity_ids=[j.entity, j.peer], metrics=["revenue"], as_of=AS_OF, period="ttm")
    assert result["status"] == "partial"
    good, missing = result["result"]["rows"]
    assert good["metrics"][0]["value"] == "100"
    assert set(good["metrics"][0]["source_fact_ids"]) == {f"quarter-{i}" for i in range(4)}
    assert missing["metrics"][0]["status"] == "unknown"
    assert missing["metrics"][0]["value"] is None


def test_earnings_journey_uses_registered_shared_period_comparison(journey):
    from quant_brain.mcp.server import mcp
    j = journey
    record(j, "old", "2023-01-01", "2023-12-31", "100")
    record(j, "new", "2024-01-01", "2024-12-31", "120")
    assert ready(j, "earnings_changes")["result"]["ready"] is True
    token = authenticated_owner.set("alice")
    try:
        response = asyncio.run(mcp.call_tool("compare_periods", {"old_fact_id": "old", "new_fact_id": "new", "as_of": AS_OF}))
    finally:
        authenticated_owner.reset(token)
    content = response[0] if isinstance(response, tuple) else response
    result = json.loads(next(item.text for item in content if item.type == "text"))
    assert Decimal(result["pct_change"]["value"]) == Decimal("20")
    assert Decimal(result["difference"]["value"]) == Decimal("20")
    assert {row["fact_id"] for row in result["pct_change"]["inputs"]} == {"old", "new"}
    assert len(j.store.list_calculations("alice")) == 2
    assert j.store.list_calculations("bob") == []


def test_cumulative_quarter_growth_shared_by_readiness_and_peers(journey):
    j = journey
    for year, q1, h1 in [(2023, "40", "140"), (2024, "80", "200")]:
        for label, end, value in [("q1", "03-31", q1), ("h1", "06-30", h1)]:
            record(j, f"{year}-{label}", f"{year}-01-01", f"{year}-{end}", value)
    earnings = ready(j, operation="earnings_changes", period="quarterly", currency=j.currency)["result"]
    peers = call(j, "compare_peers", entity_ids=[j.entity], metrics=["revenue_growth_yoy"], as_of=AS_OF,
                 period="quarterly", currency=j.currency)["result"]
    assert earnings["ready"]
    growth = peers["rows"][0]["metrics"][0]
    assert growth["status"] == "available"
    assert Decimal(growth["value"]) == 20
    assert len(growth["source_fact_ids"]) == 4


def test_readiness_conflicts_are_scoped_to_requested_metric(journey):
    j = journey
    for year, value in [(2023, "100"), (2024, "120")]:
        record(j, f"revenue-{year}", f"{year}-01-01", f"{year}-12-31", value)
    for fid, value in [("net-a", "10"), ("net-b", "20")]:
        record(j, fid, "2024-01-01", "2024-12-31", value, metric="net_income", definition="net income")
    result = ready(j, metrics=["revenue", "net_income"], currency=j.currency)["result"]
    assert [x["metric"] for x in result["usable"]] == ["revenue"]
    assert [x["metric"] for x in result["missing"]] == ["net_income"]


@pytest.mark.parametrize("code,retryable", [("no_data", False), ("invalid_input", False), ("provider_error", True)])
def test_market_history_preserves_loader_error(journey, monkeypatch, code, retryable):
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
    monkeypatch.setattr("quant_brain.core.data_loader.fetch_stock_data", lambda *a, **k: {"error": "synthetic", "error_type": code})
    result = call(journey, "get_history", listing_id=f"{journey.exchange}:SYNTH")
    assert result["error"]["code"] == code
    assert result["error"]["retryable"] is retryable
