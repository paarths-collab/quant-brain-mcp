"""Synthetic, redistributable SEC-directory and provider-contract examples."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from quant_brain.core.filing_fetch import FilingAuthError, FilingRateLimit
from quant_brain.core.filing_retrieval import RetrievalService
from quant_brain.core.financial_facts import ProviderUnavailable
from quant_brain.core.source_permissions import SourcePermissionRequired
from quant_brain.markets import us


# Source punctuation is deliberately retained. No class is inferred from a suffix.
ROWS = [
    [101, "Example Holdings Corp", "EXM-A", "NYSE"],
    [101, "Example Holdings Corp", "EXM-B", "NYSE"],
    [202, "Sample Technology Inc", "SAMP", "Nasdaq"],
    [303, "Example Fund Trust", "FUND", "Nasdaq"],
    [404, "Outside Exchange Corp", "OUT", "OTC"],
    [505, "Unknown Exchange Corp", "UNKN", None],
    [606, "Exchange Collision One Inc", "DUAL", "NYSE"],
    [707, "Exchange Collision Two Inc", "DUAL", "Nasdaq"],
]


def directory(rows=None, fields=None):
    return json.dumps({"fields": fields or ["cik", "name", "ticker", "exchange"],
                       "data": ROWS if rows is None else rows}).encode()


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_YFINANCE_ENABLED", "1")
    monkeypatch.setenv("QUANT_SEC_USER_AGENT", "Synthetic Tests test@example.invalid")
    adapter = us.USAdapter(tmp_path / "research.db")
    calls = []

    def fetch(url, **kwargs):
        calls.append((url, kwargs))
        return directory(), url

    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fetch)
    return adapter, calls


def metadata(symbol, exchange="NYQ", **extra):
    return {"symbol": symbol, "quoteType": "EQUITY", "exchange": exchange, "currency": "USD", **extra}


def test_search_retains_separate_unverified_listings_and_owner_archives(service):
    adapter, calls = service
    first = adapter.search("alice", "Example Holdings", limit=1)
    assert first["status"] == "partial"
    result = first["result"]
    assert result["total_matches"] == 2 and result["next_offset"] == 1
    item = result["listings"][0]
    assert item["entity_id"] == "US:0000000101"
    assert item["listing_id"] == "NYSE:EXM-A"
    assert item["security_type"] is None and item["identity_status"] == "unresolved"
    assert item["share_class"] is None and item["security_id"] is None
    assert item["provider_symbols"] == {"sec": "EXM-A"}
    assert adapter.listings.get("alice", item["listing_id"]) is None
    second = adapter.search("alice", "Example Holdings", limit=1, offset=1)
    assert second["result"]["listings"][0]["listing_id"] == "NYSE:EXM-B"
    assert second["result"]["source"]["retrieved_at"] == result["source"]["retrieved_at"]
    assert second["result"]["directory_status"] == "cached" and len(calls) == 1
    adapter.search("bob")
    assert len(calls) == 2
    assert calls[0][0] == us.DIRECTORY_URL
    assert calls[0][1]["max_bytes"] == 10 * 1024 * 1024
    assert adapter.search("alice")["result"]["excluded_exchange_rows"] == 2


def test_issuer_ambiguity_and_name_discovery_never_pick_first_listing(service, monkeypatch):
    adapter, _ = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: pytest.fail("Ambiguity must not probe prices"))
    result = adapter.resolve("alice", "US:0000000101")
    assert result["status"] == "ambiguous"
    assert {x["listing_id"] for x in result["result"]["candidates"]} == {"NYSE:EXM-A", "NYSE:EXM-B"}
    result = adapter.resolve("alice", "Sample Technology Inc")
    assert result["error"]["code"] == "unresolved_identity"
    assert len(result["result"]["candidates"]) == 1
    result = adapter.resolve("alice", "DUAL")
    assert result["status"] == "ambiguous"


def test_resolve_corroborates_exact_exchange_symbol_and_preserves_issuer(service, monkeypatch):
    adapter, _ = service
    probes = []

    def probe(symbol):
        probes.append(symbol)
        return metadata(symbol)

    monkeypatch.setattr(us, "_yahoo_metadata", probe)
    a = adapter.resolve("alice", "NYSE:EXM-A")["result"]["listing"]
    b = adapter.resolve("alice", "EXM-B", exchange="nyse")["result"]["listing"]
    assert a["entity_id"] == b["entity_id"] == "US:0000000101"
    assert a["listing_id"] != b["listing_id"]
    assert a["provider_symbols"] == {"sec": "EXM-A", "yahoo": "EXM-A"}
    assert a["retrieved_at"] == a["identity_evidence"][0]["retrieved_at"]
    assert a["security_type"] == "EQUITY" and a["currency"] == "USD"
    assert a["security_id"] is None and a["share_class"] is None
    assert adapter.listings.get("bob", a["listing_id"]) is None
    assert adapter.resolve("alice", "EXM.A")["error"]["code"] == "unresolved_identity"
    assert probes == ["EXM-A", "EXM-B"]  # No guessed punctuation mapping.


def test_exchange_selection_disambiguates_a_ticker(service, monkeypatch):
    adapter, _ = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: metadata(symbol, "NMS"))
    result = adapter.resolve("alice", "DUAL", "NASDAQ")
    assert result["result"]["listing"]["entity_id"] == "US:0000000707"
    assert result["result"]["listing"]["listing_id"] == "NASDAQ:DUAL"


@pytest.mark.parametrize("query", ["ABC.NS", "ABC.BO", "ABC.TO", "ABC.L", "NSE:ABC", "IN:ABC", "BSE:ABC", "LSE:ABC", "BTC-USD", "EURUSD=X", "ES=F", "^SPX"])
def test_wrong_market_and_unsupported_assets_rejected_before_network(service, monkeypatch, query):
    adapter, calls = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: pytest.fail("wrong-market provider call"))
    assert adapter.resolve("alice", query)["status"] == "unsupported"
    assert adapter.search("alice", query)["status"] == "unsupported"
    assert calls == []


def test_invalid_exchange_and_conflicting_prefix_fail_before_network(service):
    adapter, calls = service
    assert adapter.resolve("alice", "EXM-A", "OTC")["error"]["code"] == "unsupported_exchange"
    assert adapter.resolve("alice", "NYSE:EXM-A", "NASDAQ")["error"]["code"] == "invalid_input"
    assert calls == []


@pytest.mark.parametrize("query", ["OUT", "UNKN"])
def test_unsupported_or_unknown_directory_exchange_not_relabelled(service, monkeypatch, query):
    adapter, _ = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: pytest.fail("unsupported directory exchange"))
    assert adapter.resolve("alice", query)["error"]["code"] == "unsupported_exchange"


@pytest.mark.parametrize("response,code", [
    (metadata("FUND", "NMS", quoteType="ETF"), "unsupported_asset_class"),
    ({"symbol": "FUND", "exchange": "NMS"}, "insufficient_evidence"),
    (metadata("FUND", "PCX"), "unsupported_exchange"),
    (metadata("OTHER", "NMS"), "unresolved_identity"),
    (metadata("FUND", "NMS", instrumentType="MUTUALFUND"), "unsupported_asset_class"),
    ({}, "unresolved_identity"),
])
def test_funds_missing_types_and_mismatches_not_registered(service, monkeypatch, response, code):
    adapter, _ = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: response)
    result = adapter.resolve("alice", "FUND")
    assert result["error"]["code"] == code
    assert adapter.listings.get("alice", "NASDAQ:FUND") is None


def test_valid_listing_does_not_need_price_bars_or_inferred_currency(service, monkeypatch):
    adapter, _ = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: metadata(symbol, "NMS", currency=None))
    result = adapter.resolve("alice", "US:0000000202")
    assert result["status"] == "complete"
    assert result["result"]["listing"]["currency"] is None
    assert "financial-fact or price coverage" in result["assumptions"][0]


@pytest.mark.parametrize("error,code", [(FilingAuthError(403), "provider_auth_failed"),
                                         (FilingRateLimit(429), "provider_rate_limited"),
                                         (SourcePermissionRequired("denied"), "permission_denied"),
                                         (ProviderUnavailable("network"), "provider_unavailable")])
def test_directory_failure_is_not_empty_success_or_silent_refresh_fallback(service, monkeypatch, error, code):
    adapter, _ = service
    original = adapter.search("alice")["result"]["source"]

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fail)
    failed = adapter.search("new-owner")
    assert failed["status"] == "unavailable" and failed["error"]["code"] == code
    cached = adapter.search("alice", refresh=True)
    assert cached["status"] == "partial" and cached["error"]["code"] == code
    assert cached["result"]["directory_status"] == "cached_only"
    assert cached["result"]["source"]["freshness_status"] == "stale"
    assert cached["result"]["source"]["retrieved_at"] == original["retrieved_at"]
    assert cached["result"]["source"]["sha256"] == original["sha256"]


def test_old_cache_cannot_establish_current_listing(service, monkeypatch):
    adapter, _ = service
    when = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    archive = RetrievalService(adapter.path)
    archive.archive("alice", us.DIRECTORY_ENTITY, directory(), us.DIRECTORY_URL, when)

    def fail(*args, **kwargs):
        raise ProviderUnavailable("network")

    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fail)
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: pytest.fail("stale eligibility"))
    result = adapter.resolve("alice", "EXM-A")
    assert result["status"] == "unavailable"
    assert result["evidence"][0]["retrieved_at"] == when
    assert adapter.listings.get("alice", "NYSE:EXM-A") is None
    search = adapter.search("alice")
    assert search["result"]["source"]["cache_age_seconds"] > 2 * 86400


def test_malformed_refresh_does_not_replace_good_archive(service, monkeypatch):
    adapter, _ = service
    original = adapter.search("alice")["result"]["source"]
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", lambda *a, **kw: (b"<html>denied</html>", us.DIRECTORY_URL))
    result = adapter.search("alice", refresh=True)
    assert result["error"]["code"] == "provider_unavailable"
    assert result["result"]["source"]["archive_id"] == original["archive_id"]
    assert RetrievalService(adapter.path).usage("alice")["archives"] == 1


def test_metadata_failure_does_not_try_another_provider(service, monkeypatch):
    adapter, _ = service
    probes = []

    def denied(symbol):
        probes.append(symbol)
        raise SourcePermissionRequired("denied")

    monkeypatch.setattr(us, "_yahoo_metadata", denied)
    result = adapter.resolve("alice", "EXM-B")
    assert result["error"]["code"] == "permission_denied" and probes == ["EXM-B"]
    assert adapter.listings.get("alice", "NYSE:EXM-B") is None


def test_sec_identification_is_required_without_live_call(tmp_path, monkeypatch):
    adapter = us.USAdapter(tmp_path / "db")
    monkeypatch.delenv("QUANT_SEC_USER_AGENT", raising=False)
    monkeypatch.setattr("quant_brain.core.filing_fetch.public_addresses", lambda host: ["8.8.8.8"])

    class Connection:
        def __init__(self, *args):
            pass

        def request(self, *args, **kwargs):
            pytest.fail("Missing SEC identification must fail before request")

        def close(self):
            pass

    monkeypatch.setattr("quant_brain.core.filing_fetch._PinnedHTTPS", Connection)
    assert adapter.search("alice", refresh=True)["error"]["code"] == "configuration_required"


def test_supplied_class_preserved_and_issuer_only_layout_rejected(service, monkeypatch):
    adapter, _ = service
    body = directory([[101, "Example Holdings Corp", "EXM-B", "NYSE", "Class B"]],
                     ["cik", "name", "ticker", "exchange", "share_class"])
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", lambda *a, **kw: (body, us.DIRECTORY_URL))
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: metadata(symbol))
    assert adapter.resolve("alice", "EXM-B")["result"]["listing"]["share_class"] == "Class B"
    old_layout = json.dumps({"0": {"cik_str": 101, "ticker": "EXM-B", "title": "Example Holdings Corp"}}).encode()
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", lambda *a, **kw: (old_layout, us.DIRECTORY_URL))
    assert adapter.search("bob")["error"]["code"] == "provider_unavailable"


def test_listing_issuer_change_requires_review(service, monkeypatch):
    adapter, _ = service
    monkeypatch.setattr(us, "_yahoo_metadata", lambda symbol: metadata(symbol))
    adapter.resolve("alice", "EXM-A")
    replacement = directory([[999, "Another Issuer Inc", "EXM-A", "NYSE"]])
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", lambda *a, **kw: (replacement, us.DIRECTORY_URL))
    adapter.search("alice", refresh=True)
    result = adapter.resolve("alice", "EXM-A")
    assert result["error"]["code"] == "unresolved_identity"
    assert adapter.listings.get("alice", "NYSE:EXM-A")["entity_id"] == "US:0000000101"
