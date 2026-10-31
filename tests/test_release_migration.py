"""Synthetic legacy-store preservation and rollback rehearsal; never live research."""
import hashlib
from datetime import date
from decimal import Decimal
import json
import os
import sqlite3

import pytest

from quant_brain.core.fact_engine import calculate
from quant_brain.core.fact_store import FactStore
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot
from quant_brain.core.market_identity import ListingStore
from quant_brain.core.release_migration import migrate
from quant_brain.core.research_backup import restore_backup, verify_backup
from quant_brain.core.research_store import ResearchStore
from quant_brain.core.report_models import ResearchReport
from quant_brain.core.thesis_service import ThesisService
from quant_brain.core.filing_retrieval import RetrievalService
from quant_brain.core.filing_sources import FilingSources
from quant_brain.core.filing_discovery import FilingDiscovery
from quant_brain.core.company_universe import CompanyUniverse
from tests.research_report_fixtures import historical_report


def rows(path):
    """Compare exact stored values, including original serialized JSON and bytes."""
    with sqlite3.connect(path) as db:
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {name: sorted(db.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr)
                for name in names}


@pytest.fixture
def legacy(tmp_path):
    path = tmp_path / "synthetic-legacy.sqlite"
    facts, jobs = FactStore(path), ResearchStore(path)
    report = historical_report()
    report["evidence"][0]["url"] = "urn:tool:quant_internal:get_quote"
    report["claim_states"]["company_c1"]["evidence_retrieval"]["company_e1"] = "tool_evidence"
    job_ids = {}
    for owner in ("alice", "bob"):
        for status in ("completed", "failed", "cancelled", "queued", "running"):
            job = jobs.create(owner, "Synthetic legacy question", ["EXAMPLE.NS", "UNRESOLVED", "BRK.B"], "quick")
            jobs.event(owner, job["id"], "historical-reviewer", {"synthetic": True, "evidence_ids": ["company_e1"]})
            jobs.update(owner, job["id"], status=status, stage="old-" + status, error="original error " + status,
                        report=report)
            job_ids[owner, status] = job["id"]
        snapshot = SourceSnapshot(id="same-source", provider="synthetic_fixture", retrieved_at="2025-03-01T00:00:00Z",
                                  published_at="2025-03-01T00:00:00Z", url="https://example.com/synthetic-original")
        old = FinancialFact(id="same-prior", entity_id="IN:LEGACY-KEY", metric="revenue", metric_definition="synthetic",
            value="100", raw_value="100", raw_unit="INR", scale="ones", kind="monetary", currency="INR",
            period_start="2023-01-01", period_end="2023-12-31", basis="consolidated",
            available_at="2025-03-01T00:00:00Z", source_id=snapshot.id, source_locator="synthetic/table/1")
        current = old.model_copy(update={"id": "same-current", "value": Decimal("120"),
                                       "raw_value": "120", "period_start": date(2024, 1, 1),
                                       "period_end": date(2024, 12, 31)})
        facts.add_batch(owner, snapshots=[snapshot], facts=[old, current], job_id=job_ids[owner, "completed"])
        result = calculate("pct_change", [old, current])
        facts.save_calculation(owner, result, job_id=job_ids[owner, "completed"])
        theses = ThesisService(path)
        thesis = theses.create_thesis(owner, old.entity_id, "Synthetic thesis", "Synthetic revenue rule",
            [{"id": "revenue", "label": "Synthetic revenue", "baseline_fact_id": old.id,
              "measure": "value", "operator": "gte", "threshold": "90"}], "2025-04-01T00:00:00Z")
        theses.evaluate_thesis(owner, thesis["thesis"]["id"],
            [{"assumption_id": "revenue", "fact_id": current.id}], "2025-05-01T00:00:00Z")
        FilingSources(path).configure(owner, "US:0000000101", [{"market": "US", "entity_id": "US:0000000101",
            "entity_name": "Synthetic Example Corporation", "url": "https://www.sec.gov/Archives/edgar/data/101/synthetic.htm",
            "available_at": "2025-03-01T00:00:00Z", "expected_period_end": "2024-12-31"}])
        FilingDiscovery(path).configure(owner, "US:0000000101", "Synthetic Example Corporation", "US",
            "https://www.sec.gov/Archives/edgar/data/101/synthetic.xml")
        CompanyUniverse(path).register(owner, old.entity_id, "Synthetic Legacy Limited", "IN")
        RetrievalService(path).archive(owner, old.entity_id, b"Synthetic redistributable retained original\n",
                                      "https://example.com/synthetic-original", "2025-03-01T00:00:00Z", origin="uploaded_filing")
        for symbol in ("CLASS.A", "CLASS.B"):
            ListingStore(path).put(owner, {"listing_id": "NYSE:" + symbol, "entity_id": "US:0000000101",
                "market": "US", "country": "US", "exchange": "NYSE", "symbol": symbol,
                "security_type": "EQUITY", "identity_status": "resolved", "share_class": None,
                "provider_symbols": {"yahoo": symbol.replace(".", "-")},
                "source_url": "https://example.com/synthetic-directory", "retrieved_at": "2025-03-01T00:00:00Z"})
    # Independent sentinel rows represent every existing payload-bearing record family.
    # The migration is deliberately schema-agnostic for these retained records.
    tables = ("valuation_inputs", "desk_imports", "research_guidance")
    with facts._connection() as db:
        for name in tables:
            db.execute(f'CREATE TABLE "{name}" (owner TEXT, id TEXT, payload TEXT, PRIMARY KEY(owner,id))')
            for owner in ("alice", "bob"):
                db.execute(f'INSERT INTO "{name}" VALUES (?,?,?)',
                           (owner, "colliding-local-id", json.dumps({"synthetic": True, "issuer": "IN:LEGACY-KEY", "source": "same-source", "owner": owner})))
        db.execute("CREATE TABLE desk_watches(owner TEXT, id TEXT, payload TEXT, lease_until TEXT)")
        db.execute("INSERT INTO desk_watches VALUES ('alice','watch','synthetic-watch',NULL)")
        # Preserve source checks, pins and disclosure observations in their real schemas.
        db.execute("INSERT INTO filing_source_checks VALUES ('alice','US:0000000101','{}','2025-03-01T00:00:00Z')")
        db.execute("INSERT INTO filing_source_pins VALUES ('alice','US:0000000101','source-key',?)", (hashlib.sha256(b"synthetic").hexdigest(),))
        db.execute("INSERT INTO discovery_seen VALUES ('alice','US:0000000101','entry','2025-03-01T00:00:00Z')")
        db.execute("INSERT INTO discovery_proofs VALUES ('alice','US:0000000101','entry','2025-03-01T00:00:00Z','{}')")
    return path, job_ids, report


def test_transactional_migration_preserves_every_existing_table_and_restore(legacy, tmp_path):
    path, ids, report = legacy
    before = rows(path)
    backup = tmp_path / "before.zip"
    outcome = migrate(path, backup)
    assert outcome["status"] == "applied" and outcome["retired_jobs"] == 4
    assert verify_backup(backup) == outcome["backup"]
    after = rows(path)
    for table, payload in before.items():
        if table != "research_jobs":
            assert after[table] == payload, table
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        originals = {row[0]: row for row in before["research_jobs"]}
        retirements = db.execute("SELECT * FROM legacy_job_retirements").fetchall()
        assert len(retirements) == 4
        for retired in retirements:
            original = json.loads(retired["original_record"])
            assert tuple(original.values()) == originals[original["id"]]
            assert original["status"] in {"queued", "running"}
            assert original["stage"] == "old-" + original["status"]
            assert original["error"] == "original error " + original["status"]
        for status in ("completed", "failed", "cancelled"):
            for owner in ("alice", "bob"):
                assert tuple(db.execute("SELECT * FROM research_jobs WHERE id=?", (ids[owner, status],)).fetchone()) == originals[ids[owner, status]]
    restarted = ResearchStore(path)
    for owner in ("alice", "bob"):
        for status in ("queued", "running"):
            job = restarted.get(owner, ids[owner, status])
            assert job["status"] == "failed" and job["stage"] == "legacy_runtime_retired"
            assert job["report"] == report and len(job["events"]) == 1
        assert restarted.get("foreign", ids[owner, "completed"]) is None
    assert rows(path) == after  # restart/read cannot recover a worker or mutate jobs
    for owner, tid, *_ in after["thesis_definitions"]:
        assert len(ThesisService(path).get_thesis(owner, tid)["checkpoints"]) == 1
    assert rows(path) == after
    second = migrate(path, tmp_path / "second.zip")
    assert second["status"] == "already_applied" and second["retired_jobs"] == 0
    assert rows(path) == after
    restored = tmp_path / "restored.sqlite"
    restore_backup(backup, restored)
    assert rows(restored) == before
    assert ResearchStore(restored).get("alice", ids["alice", "running"])["status"] == "running"
    if os.name != "nt":
        assert backup.stat().st_mode & 0o777 == 0o600
        assert restored.stat().st_mode & 0o777 == 0o600


def test_failure_before_commit_rolls_back_schema_retirement_and_all_payloads(legacy, tmp_path):
    path, _, _ = legacy
    before = rows(path)
    def injected_failure(db):
        assert db.execute("SELECT count(*) FROM legacy_job_retirements").fetchone()[0] == 4
        db.execute("DELETE FROM facts")
        raise RuntimeError("synthetic injected migration failure")
    backup = tmp_path / "failed-migration.zip"
    with pytest.raises(RuntimeError, match="synthetic injected"):
        migrate(path, backup, _before_commit=injected_failure)
    assert rows(path) == before
    restore_backup(backup, tmp_path / "failure-restored.sqlite")
    assert rows(tmp_path / "failure-restored.sqlite") == before


@pytest.mark.parametrize("kind", ["facts-only", "research-only"])
def test_existing_single_store_profiles_can_backup_migrate_and_restore(kind, tmp_path):
    path = tmp_path / "single.sqlite"
    if kind == "facts-only":
        with FactStore(path)._connection():
            pass
    else:
        ResearchStore(path).create("alice", "Synthetic historical question", ["UNRESOLVED"], "quick")
    before = rows(path)
    archive = tmp_path / "single.zip"
    assert migrate(path, archive)["status"] == "applied"
    restore_backup(archive, tmp_path / "single-restored.sqlite")
    assert rows(tmp_path / "single-restored.sqlite") == before


def test_historical_schema_accepts_urn_and_preserves_model_review_warning(legacy):
    _, _, report = legacy
    parsed = ResearchReport.model_validate(report)
    assert parsed.verification_basis == "model_review"
    assert str(parsed.evidence[0].url) == "urn:tool:quant_internal:get_quote"
    assert parsed.claims[0].id == "company_c1"
    assert parsed.claim_states["company_c1"].state == "model_reviewed_verified"
    assert "Historical model review" in parsed.warnings
