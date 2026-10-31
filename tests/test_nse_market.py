"""Redistributable synthetic NSE directory fixtures; no live provider claims."""
import pytest

from quant_brain.core.company_universe import CompanyUniverse
from quant_brain.core.financial_facts import ProviderRateLimited, ProviderUnavailable
from quant_brain.core.source_permissions import SourcePermissionRequired
from quant_brain.markets.nse import DIRECTORY_URL, NSEAdapter


DIRECTORY = b"""SYMBOL,NAME OF COMPANY, SERIES, ISIN NUMBER
ALPHA,Alpha Example Limited,EQ,IN0000000001
ALPHAB,Alpha Example Limited,EQ,
M&M,Example Motors Limited,EQ,IN0000000019
BETA,Beta Example Limited,BE,
MYSTERY,Mystery Example Limited,,
"""


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", lambda url, **kwargs: (DIRECTORY, url))
    return NSEAdapter(tmp_path / "facts.sqlite")


def test_search_verified_security_metadata_and_owner_scope(adapter):
    out = adapter.search("alice", "alpha")
    assert out["status"] == "complete"
    assert out["market"] == "NSE" and out["schema_version"] == "1.0"
    result = out["result"]
    assert result["coverage"] == "official_directory_metadata_only"
    assert result["directory_status"] == "live_checked"
    assert result["total_matches"] == 2
    item = result["listings"][0]
    assert item["listing_id"] == "NSE:ALPHA" and item["entity_id"] == "IN:ALPHA"
    assert item["provider_symbols"] == {"yahoo": "ALPHA.NS"}
    assert item["security_type"] == "EQUITY" and item["series"] == "EQ"
    assert item["security_id"] == "IN0000000001"
    assert item["share_class"] is None and item["currency"] is None
    assert result["listings"][1]["security_id"] is None
    assert adapter.listings.get("bob", "NSE:ALPHA") is None
    assert out["evidence"][0]["source_url"] == DIRECTORY_URL
    assert out["evidence"][0]["retrieved_at"] == result["source"]["retrieved_at"]
    assert out["evidence"][0]["observed_at"] is None


@pytest.mark.parametrize("query", ["ALPHA", "alpha.ns", "NSE:ALPHA", "IN:ALPHA"])
def test_exact_spellings_resolve(adapter, query):
    out = adapter.resolve("alice", query)
    assert out["status"] == "complete"
    assert out["result"]["listing"]["listing_id"] == "NSE:ALPHA"
    assert "nse_get_readiness" in out["next_actions"]


def test_name_is_discovery_never_first_result(adapter):
    out = adapter.resolve("alice", "Alpha Example Limited")
    assert out["status"] == "ambiguous" and out["error"]["code"] == "ambiguous_identity"
    assert len(out["result"]["candidates"]) == 2
    only = adapter.resolve("alice", "Example Motors Limited")
    assert only["status"] == "ambiguous"
    assert only["result"]["candidates"][0]["symbol"] == "M&M"


@pytest.mark.parametrize("query,code", [
    ("US:0000000001", "wrong_market"), ("NYSE:ALPHA", "wrong_market"),
    ("NASDAQ:ALPHA", "wrong_market"), ("ALPHA.BO", "wrong_market"),
    ("BSE:ALPHA", "wrong_market"), ("LSE:ALPHA", "unsupported_exchange"),
    ("ALPHA.L", "wrong_market"), ("ALPHA.DE", "wrong_market"),
    ("ALPHA.T", "wrong_market"), ("BTC-USD", "unsupported_asset_class"),
    ("USDINR=X", "unsupported_asset_class"), ("^NSEI", "unsupported_asset_class"),
])
def test_wrong_market_fails_before_directory(adapter, monkeypatch, query, code):
    def forbidden(*args, **kwargs):
        pytest.fail("wrong-market input reached directory retrieval")
    monkeypatch.setattr(CompanyUniverse, "lookup_listed_companies", forbidden)
    assert adapter.search("alice", query)["error"]["code"] == code
    assert adapter.resolve("alice", query)["error"]["code"] == code


@pytest.mark.parametrize("exchange", ["NYSE", "BSE", "LSE", [], 4])
def test_unsupported_exchange_fails_before_retrieval(adapter, monkeypatch, exchange):
    monkeypatch.setattr(CompanyUniverse, "lookup_listed_companies", lambda *a, **kw: pytest.fail("unexpected retrieval"))
    assert adapter.resolve("alice", "ALPHA", exchange)["status"] == "unsupported"


@pytest.mark.parametrize("kwargs", [{"limit": True}, {"limit": 101}, {"offset": -1}, {"refresh": 1}])
def test_bad_arguments_do_not_fetch(adapter, monkeypatch, kwargs):
    monkeypatch.setattr(CompanyUniverse, "lookup_listed_companies", lambda *a, **kw: pytest.fail("unexpected retrieval"))
    assert adapter.search("alice", **kwargs)["error"]["code"] == "invalid_input"
    assert adapter.resolve("", "ALPHA")["error"]["code"] == "invalid_input"


def test_missing_unsupported_and_unknown_security(adapter):
    assert adapter.search("alice", "absent")["result"]["listings"] == []
    assert adapter.search("alice", "absent")["status"] == "complete"
    assert adapter.resolve("alice", "absent")["error"]["code"] == "unresolved_identity"
    for query in ("BETA", "MYSTERY"):
        out = adapter.search("alice", query)
        assert out["status"] == "unavailable"
        assert out["result"]["omitted"] and out["unknowns"]
        assert adapter.listings.get("alice", "NSE:" + query) is None


def test_archive_without_series_cannot_establish_equity(adapter, monkeypatch):
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", lambda url, **kw: (b"SYMBOL,NAME OF COMPANY\nALPHA,Alpha Example Limited\n", url))
    out = adapter.search("alice", "ALPHA")
    assert out["status"] == "unavailable"
    assert out["result"]["omitted"][0]["reason"] == "unknown_security_type"


def test_cache_staleness_preserves_original_source_time(adapter, monkeypatch):
    live = adapter.search("alice", "ALPHA")
    cached = adapter.search("alice", "ALPHA")
    assert cached["result"]["directory_status"] == "cached"
    assert cached["evidence"][0]["retrieved_at"] == live["evidence"][0]["retrieved_at"]
    def fail(*args, **kwargs):
        raise ProviderUnavailable("synthetic provider failure")
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fail)
    stale = adapter.search("alice", "ALPHA", refresh=True)
    assert stale["status"] == "partial" and stale["unknowns"]
    assert stale["result"]["directory_status"] == "cached_only"
    assert stale["evidence"][0]["retrieved_at"] == live["evidence"][0]["retrieved_at"]
    assert stale["result"]["source"]["archive_id"] == live["result"]["source"]["archive_id"]
    assert adapter.search("bob", "ALPHA")["error"]["code"] == "provider_unavailable"


@pytest.mark.parametrize("exception,code,retryable", [
    (ProviderRateLimited("synthetic rate limit"), "provider_rate_limited", True),
    (ProviderUnavailable("synthetic failure"), "provider_unavailable", True),
    (SourcePermissionRequired("synthetic denial"), "permission_denied", False),
])
def test_provider_failures_are_not_empty_success(adapter, monkeypatch, exception, code, retryable):
    def fail(*args, **kwargs):
        raise exception
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fail)
    out = adapter.resolve("alice", "ALPHA")
    assert out["status"] == "unavailable" and out["result"] is None
    assert out["error"]["code"] == code and out["error"]["retryable"] is retryable


def test_actual_source_permission_gate_prevents_network(tmp_path, monkeypatch):
    monkeypatch.delenv("QUANT_EXCHANGE_FETCH_ENABLED", raising=False)
    monkeypatch.setattr("quant_brain.core.filing_fetch.public_addresses", lambda *a: pytest.fail("permission denial reached DNS"))
    out = NSEAdapter(tmp_path / "facts.sqlite").resolve("alice", "ALPHA")
    assert out["status"] == "unavailable" and out["error"]["code"] == "permission_denied"


@pytest.mark.parametrize("query", ["NSE:", "IN:", "NSE:US:ALPHA"])
def test_malformed_namespaced_query_does_not_fetch(adapter, monkeypatch, query):
    monkeypatch.setattr(CompanyUniverse, "lookup_listed_companies", lambda *a, **kw: pytest.fail("unexpected retrieval"))
    assert adapter.resolve("alice", query)["error"]["code"] == "invalid_input"


def test_stable_existing_issuer_mapping_is_retained(adapter):
    item = adapter.resolve("alice", "ALPHA")["result"]["listing"]
    # Establish a synthetic rename mapping in a separate owner, without rewriting
    # the already stored identity for the original owner.
    item = {**item, "entity_id": "IN:LEGACY-KEY"}
    adapter.listings.put("bob", item)
    renamed = adapter.resolve("bob", "ALPHA")["result"]["listing"]
    assert renamed["entity_id"] == "IN:LEGACY-KEY"
    assert adapter.resolve("bob", "IN:LEGACY-KEY")["result"]["listing"]["symbol"] == "ALPHA"


def test_pagination_and_inherited_listing_lookup(adapter):
    first = adapter.search("alice", limit=1)
    assert first["status"] == "partial"  # Unsupported security series are visible.
    assert first["result"]["next_offset"] == 1
    second = adapter.search("alice", limit=1, offset=1)
    assert first["result"]["listings"][0] != second["result"]["listings"][0]
    listing = first["result"]["listings"][0]
    assert adapter._listing("alice", listing["listing_id"]) == listing


def test_failed_refresh_cannot_resolve_from_cached_directory(adapter, monkeypatch):
    adapter.search("alice", "ALPHA")
    def fail(*a, **kw):
        raise ProviderUnavailable("synthetic denial")
    monkeypatch.setattr("quant_brain.core.filing_fetch.fetch_filing_result", fail)
    result = adapter.resolve("alice", "ALPHA")
    assert result["status"] == "unavailable" and result["error"]["code"] == "stale_evidence"
    assert all(x["identity_status"] == "unresolved" for x in result["result"]["listings"])
