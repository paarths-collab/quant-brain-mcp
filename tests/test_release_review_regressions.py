"""Independent review reproductions; synthetic data, no live provider checks."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from quant_brain.core.research_service import ResearchService
from quant_brain.core.research_store import ResearchStore
from quant_brain.core.release_migration import migrate
from quant_brain.markets.nse import DIRECTORY_URL, NSEAdapter
from quant_brain.tools.trading.alerts import _quote_eligibility
from quant_brain.tools.trading.watchlist import scan_frames


NOW = datetime(2026, 10, 31, 12, tzinfo=timezone.utc)
AS_OF = "2025-06-01T00:00:00Z"


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz is not None else NOW.replace(tzinfo=None)

    monkeypatch.setattr("quant_brain.markets.base.datetime", FrozenDatetime)
    return NSEAdapter(tmp_path / "synthetic.sqlite")


def listing(adapter, *, retrieved_at=None):
    item = {
        "listing_id": "NSE:SYNTH", "entity_id": "IN:SYNTH", "symbol": "SYNTH",
        "market": "NSE", "country": "IN", "exchange": "NSE",
        "security_type": "EQUITY", "identity_status": "resolved",
        "security_id": "IN0000000001", "isin": "IN0000000001",
        "provider_symbols": {"yahoo": "SYNTH.NS"},
        "source_url": DIRECTORY_URL, "retrieved_at": retrieved_at or NOW.isoformat(),
    }
    return adapter.listings.put("alice", item)


def forbidden_provider(*args, **kwargs):
    pytest.fail("An ineligible listing reached a price provider")


@pytest.mark.parametrize("operation", ["quote", "history"])
@pytest.mark.parametrize("age", [timedelta(days=2), timedelta(seconds=-60)])
def test_expired_or_future_listing_cannot_reach_price_provider(adapter, monkeypatch, operation, age):
    item = listing(adapter, retrieved_at=(NOW - age).isoformat())
    monkeypatch.setattr("quant_brain.tools.trading.quotes.get_quotes", forbidden_provider)
    monkeypatch.setattr("quant_brain.core.data_loader.fetch_stock_data", forbidden_provider)
    monkeypatch.setattr(adapter, "resolve", forbidden_provider)
    with pytest.raises(ValueError) as error:
        getattr(adapter, operation)("alice", item["listing_id"])
    assert getattr(error.value, "code", None) == "stale_evidence"
    assert adapter.listings.get("alice", item["listing_id"]) == item


@pytest.mark.parametrize("field", ["security_id", "isin"])
def test_conflicting_security_identifier_preserves_previous_listing(adapter, field):
    previous = listing(adapter)
    changed = {**previous, field: "IN0000000002"}
    with pytest.raises(ValueError):
        adapter.listings.put("alice", changed)
    assert adapter.listings.get("alice", previous["listing_id"]) == previous


def test_nse_changed_isin_does_not_reassign_a_stored_issuer(adapter):
    previous = listing(adapter)
    row = {"SYMBOL": "SYNTH", "NAME OF COMPANY": "Synthetic Company Limited",
           "SERIES": "EQ", "ISIN NUMBER": "IN0000000002"}
    source = {"source_url": DIRECTORY_URL, "retrieved_at": NOW.isoformat()}
    with pytest.raises(ValueError):
        adapter._make_listing("alice", row, source)
    assert adapter.listings.get("alice", "NSE:SYNTH") == previous


def test_failed_nse_refresh_cannot_resolve_or_store_a_cached_candidate(adapter, monkeypatch):
    source = {"source_url": DIRECTORY_URL, "retrieved_at": NOW.isoformat(),
              "archive_id": "synthetic-directory", "sha256": "a" * 64}
    row = {"SYMBOL": "SYNTH", "NAME OF COMPANY": "Synthetic Company Limited", "SERIES": "EQ"}
    calls = []

    def directory(owner, refresh):
        calls.append(refresh)
        return {"source": source, "status": "cached_only", "warning": "Synthetic refresh failure"}, [row]

    monkeypatch.setattr(adapter, "_directory", directory)
    result = adapter.resolve("alice", "SYNTH")
    assert calls and calls[0] is True
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "stale_evidence"
    assert adapter.listings.get("alice", "NSE:SYNTH") is None


def test_peer_comparison_without_any_usable_cells_is_unavailable(adapter):
    listing(adapter)
    result = adapter.peers("alice", ["IN:SYNTH"], ["revenue"], AS_OF)
    assert result["status"] == "unavailable"
    cell = result["result"]["rows"][0]["metrics"][0]
    assert cell["status"] == "unknown" and cell["value"] is None
    assert result["unknowns"]


def test_readiness_without_any_usable_metric_is_unavailable(adapter):
    listing(adapter)
    result = adapter.readiness("alice", "IN:SYNTH", "company_review", ["revenue"], AS_OF)
    assert result["status"] == "unavailable"
    assert result["result"]["usable"] == []
    assert result["result"]["ready"] is False
    assert result["unknowns"] and result["next_actions"]


def test_partial_sync_does_not_become_complete_at_the_market_boundary(adapter, monkeypatch):
    listing(adapter)
    payload = {"imports": [{"id": "synthetic-import"}],
               "discovery": {"status": "partial", "gaps": [{"reason": "Synthetic missing document"}]},
               "warnings": ["Synthetic source coverage is incomplete"]}
    monkeypatch.setattr("quant_brain.core.filing_monitor.FilingMonitor.sync_company_filings",
                        lambda *args, **kwargs: payload)
    result = adapter.sync("alice", "IN:SYNTH")
    assert result["status"] == "partial"
    assert result["result"] == payload
    assert result["unknowns"]


@pytest.mark.parametrize("status", ["queued", "running"])
def test_pending_historical_report_explicitly_discloses_inactive_execution(tmp_path, status):
    store = ResearchStore(tmp_path / "jobs.sqlite")
    job = store.create("alice", "Synthetic historical question", ["SYNTH"], "quick")
    if status == "running":
        store.update("alice", job["id"], status="running", stage="historical-stage")
    before = store.get("alice", job["id"])
    result = ResearchService(store).report("alice", job["id"])
    assert result["status"] == status and result["report"] is None
    assert result["execution_active"] is False
    assert result["migration_required"] is True
    assert store.get("alice", job["id"]) == before


def test_research_only_migration_replays_with_the_original_backup_path(tmp_path):
    path, backup = tmp_path / "jobs.sqlite", tmp_path / "backup.zip"
    store = ResearchStore(path)
    job = store.create("alice", "Synthetic historical question", ["SYNTH"], "quick")
    assert migrate(path, backup)["status"] == "applied"
    archived = backup.read_bytes()
    retired = store.get("alice", job["id"])
    assert migrate(path, backup)["status"] == "already_applied"
    assert backup.read_bytes() == archived
    assert store.get("alice", job["id"]) == retired


def test_foreign_and_missing_cancel_are_indistinguishable(tmp_path):
    store = ResearchStore(tmp_path / "jobs.sqlite")
    job = store.create("alice", "Synthetic historical question", ["SYNTH"], "quick")
    service = ResearchService(store)
    assert service.cancel("bob", job["id"]) == service.cancel("bob", "absent")
    assert service.cancel("bob", job["id"]) == {"error": "Research job not found"}
    assert store.get("alice", job["id"])["status"] == "queued"


def test_weekly_observations_do_not_establish_a_daily_52_week_high():
    index = pd.date_range("2025-01-01", periods=53, freq="7D")
    frame = pd.DataFrame({"Close": 100., "Open": 100., "High": 101., "Low": 99., "Volume": 100.}, index=index)
    result = scan_frames({"SYNTH": frame})
    assert result["failed"] == []
    row = result["results"][0]
    assert row["pct_from_52w_high"] is None
    assert "near_52w_high" not in row["rules_fired"]


def test_batch_observation_time_does_not_make_an_untimestamped_quote_eligible():
    batch = {"market_timestamp": NOW.isoformat(), "fetched_at": NOW.isoformat(),
             "freshness_status": "fresh", "provider": "synthetic", "currency": "USD",
             "exchange_timezone": "America/New_York"}
    reason, _ = _quote_eligibility({"last_price": 100}, batch, NOW)
    assert reason == "invalid_or_missing_observation_time"


@pytest.mark.parametrize("name", ["generate_chart_pack", "generate_charts", "plot_charts"])
def test_read_only_chart_aliases_refuse_before_creating_artifacts(monkeypatch, name):
    from quant_brain.mcp import server

    monkeypatch.setenv("QUANT_READ_ONLY", "true")
    monkeypatch.setattr(server, "build_chart_pack", forbidden_provider)
    assert getattr(server, name)(["SYNTH"])["code"] == "read_only_mode"
