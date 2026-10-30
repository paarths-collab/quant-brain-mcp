"""Synthetic regressions found during independent retrieval integration review."""
import json

import pytest

from quant_brain.core.filing_monitor import FilingMonitor
from quant_brain.core.financial_facts import InsufficientEvidence, ProviderUnavailable
from tests.test_filing_monitor import A1, A2, ENTITY, OWNER, CUTOFF, companyfacts


URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json"


def source(accession=A1):
    return dict(market="US", entity_id=ENTITY, entity_name="Demo Corp", accession=accession, url=URL,
                available_at="2025-05-02T04:00:00Z" if accession == A1 else "2025-08-02T04:00:00Z",
                expected_period_end="2025-03-31" if accession == A1 else "2025-06-30")


def original(monitor, payload, *, stale=False):
    body = json.dumps(payload).encode()
    aid = monitor.retrieval.archive(OWNER, ENTITY, body, URL)
    _, receipt = monitor.retrieval.read(OWNER, ENTITY, aid)
    return body, {**receipt, "stale": stale, "attempts": []}


def test_cached_only_check_does_not_silently_add_facts(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / "facts.db")
    cached = original(monitor, companyfacts(), stale=True)
    monitor.configure_filing_sources(OWNER, ENTITY, [source()])
    monkeypatch.setattr(monitor, "_sync_sec", lambda *a: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr(monitor.retrieval, "retrieve", lambda *a, **k: cached)
    with pytest.raises(ProviderUnavailable):
        monitor.sync_company_filings(OWNER, ENTITY, CUTOFF, allow_cached=True)
    assert monitor.store.list_facts(OWNER) == []


def test_duplicate_import_receipt_keeps_exact_snapshot_bytes(tmp_path):
    monitor = FilingMonitor(tmp_path / "facts.db")
    initial = original(monitor, companyfacts())
    first = monitor._import(OWNER, source(), CUTOFF, _retrieved=initial)
    changed = companyfacts()
    changed["unrelated_metadata"] = "new companyfacts response; same accession facts"
    latest = original(monitor, changed)
    duplicate = monitor._import(OWNER, source(), CUTOFF, _retrieved=latest)
    assert duplicate["duplicate"] and duplicate["fact_ids"] == first["fact_ids"]
    assert duplicate["source_receipt"]["sha256"] == duplicate["snapshot"]["content_hash"]


def test_sec_partial_commit_is_reported_in_sync_result(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / "facts.db")
    submissions = {"cik": 1, "filings": {"recent": {
        "form": ["10-Q", "10-Q"], "accessionNumber": [A1, A2],
        "filingDate": ["2025-05-01", "2025-08-01"],
    }}}
    monkeypatch.setattr("quant_brain.core.filing_monitor._sec_get", lambda path: json.dumps(submissions if "/submissions/" in path else companyfacts()).encode())
    real_import = monitor._import
    def fail_second(owner, doc, as_of, **kwargs):
        if doc["accession"] == A2:
            raise ValueError("unsupported later report")
        return real_import(owner, doc, as_of, **kwargs)
    monkeypatch.setattr(monitor, "_import", fail_second)
    result = monitor.sync_company_filings(OWNER, ENTITY, CUTOFF)
    assert result["source_check"]["status"] == "partial"
    assert result["updated_fact_ids"]
    assert result["discovery"]["gaps"]


def test_cached_replay_matches_requested_accession(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / "facts.db")
    fetched = original(monitor, companyfacts())
    monitor._import(OWNER, source(A1), CUTOFF, _retrieved=fetched)
    second = monitor._import(OWNER, source(A2), CUTOFF, _retrieved=fetched)
    monitor.configure_filing_sources(OWNER, ENTITY, [source(A2)])
    monkeypatch.setattr(monitor, "_sync_sec", lambda *a: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr(monitor.retrieval, "retrieve", lambda *a, **k: (fetched[0], {**fetched[1], "stale": True}))
    result = monitor.sync_company_filings(OWNER, ENTITY, CUTOFF, allow_cached=True)
    assert result["imports"][0]["snapshot"]["document_id"] == A2
    assert result["imports"][0]["fact_ids"] == second["fact_ids"]


def test_cached_replay_obeys_historical_cutoff(tmp_path, monkeypatch):
    monitor = FilingMonitor(tmp_path / "facts.db")
    fetched = original(monitor, companyfacts())
    monitor._import(OWNER, source(A2), CUTOFF, _retrieved=fetched)
    monitor.configure_filing_sources(OWNER, ENTITY, [source(A2)])
    monkeypatch.setattr(monitor, "_sync_sec", lambda *a: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr(monitor.retrieval, "retrieve", lambda *a, **k: (fetched[0], {**fetched[1], "stale": True}))
    with pytest.raises(ProviderUnavailable):
        monitor.sync_company_filings(OWNER, ENTITY, "2025-07-01T00:00:00+00:00", allow_cached=True)


def test_ingest_preserves_partial_result_on_url_failure(tmp_path, monkeypatch):
    from tests.test_filing_monitor import document
    monitor = FilingMonitor(tmp_path / "facts.db")
    monkeypatch.setattr(monitor.retrieval, "retrieve", lambda *a, **k: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    result = monitor.ingest_company_filings(OWNER, [document(A1), source(A2)], CUTOFF)
    assert len(result["imports"]) == 1
    assert result["updated_fact_ids"]
    assert result["failures"][0]["index"] == 1


def test_same_url_cannot_reuse_metadata_for_new_report_period(tmp_path):
    monitor = FilingMonitor(tmp_path / "facts.db")
    changed = companyfacts()
    record = changed["facts"]["us-gaap"]["Revenues"]["units"]["USD"][0]
    record.update(start="2025-04-01", end="2025-06-30")
    fetched = original(monitor, changed)
    with pytest.raises(InsufficientEvidence, match="expected_period_end"):
        monitor._import(OWNER, source(A1), CUTOFF, _retrieved=fetched)
    assert monitor.store.list_facts(OWNER) == []
