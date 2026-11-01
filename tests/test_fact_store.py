"""Owner-scoped fact storage on a temporary SQLite file."""
from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from quant_brain.core.fact_engine import calculate
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot

UTC = timezone.utc
FY25 = (date(2024, 4, 1), date(2025, 3, 31))


def make_fact(fid="f1", **kw):
    base = dict(
        id=fid, entity_id="TCS.NS", metric="revenue", value="100", scale="crore", kind="monetary",
        currency="INR", raw_value="100", raw_unit="INR crore", period_start=FY25[0], period_end=FY25[1],
        basis="consolidated", source_id="s1", source_locator="p1",
    )
    base.update(kw)
    return FinancialFact(**base)


def make_snapshot(sid="s1", **kw):
    base = dict(id=sid, provider="fake", retrieved_at=datetime(2025, 5, 1, tzinfo=UTC))
    base.update(kw)
    return SourceSnapshot(**base)


@pytest.fixture
def store(tmp_path):
    return FactStore(tmp_path / "facts.sqlite3")


def test_owner_isolation(store):
    store.add_snapshot("alice", make_snapshot())
    store.add_fact("alice", make_fact(), job_id="j1")
    calc = calculate("ratio", [make_fact("a"), make_fact("b", metric="ebitda")])
    store.save_calculation("alice", calc, job_id="j1")
    assert store.get_fact("bob", "f1") is None
    assert store.get_snapshot("bob", "s1") is None
    assert store.get_calculation("bob", calc.id) is None
    assert store.list_facts("bob") == [] and store.list_facts("bob", job_id="j1") == []
    assert store.list_calculations("bob") == []
    # The same id under another owner is an independent row.
    assert store.add_fact("bob", make_fact(value="7", raw_value="7")) is True
    assert store.get_fact("alice", "f1").value == Decimal("100")
    assert store.get_fact("bob", "f1").value == Decimal("7")


def test_add_is_idempotent_and_conflict_is_rejected(store):
    assert store.add_snapshot("alice", make_snapshot()) is True
    assert store.add_snapshot("alice", make_snapshot()) is False
    with pytest.raises(ValueError, match="immutable"):
        store.add_snapshot("alice", make_snapshot(url="https://example.com/x"))
    assert store.add_fact("alice", make_fact()) is True
    assert store.add_fact("alice", make_fact()) is False
    assert store.add_fact("alice", make_fact().model_dump(mode="json")) is False  # dict input
    with pytest.raises(ValueError, match="new id"):
        store.add_fact("alice", make_fact(value="101", raw_value="101"))
    assert len(store.list_facts("alice")) == 1
    assert store.get_fact("alice", "f1").value == Decimal("100")


def test_fact_reused_by_a_second_job_is_listed_under_both(store):
    store.add_snapshot("alice", make_snapshot(), job_id="j1")
    assert store.add_fact("alice", make_fact(), job_id="j1") is True
    assert store.add_fact("alice", make_fact(), job_id="j2") is False  # row exists; link is still written
    assert store.add_fact("alice", make_fact(), job_id="j2") is False  # and linking is idempotent
    assert [f.id for f in store.list_facts("alice", job_id="j1")] == ["f1"]
    assert [f.id for f in store.list_facts("alice", job_id="j2")] == ["f1"]
    assert len(store.list_facts("alice")) == 1
    assert store.list_facts("alice", job_id="j3") == [] and store.list_facts("bob", job_id="j1") == []


def test_fact_recorded_without_job_can_be_linked_later(store):
    store.add_snapshot("alice", make_snapshot())
    store.add_fact("alice", make_fact())
    assert store.list_facts("alice", job_id="j1") == []
    store.add_fact("alice", make_fact(), job_id="j1")
    assert [f.id for f in store.list_facts("alice", job_id="j1")] == ["f1"]
    store.link("alice", "j2", facts=["f1"], snapshots=["s1"])
    store.link("alice", "j2", facts=[" f1 "])  # idempotent, ids are stripped
    assert [f.id for f in store.list_facts("alice", job_id="j2")] == ["f1"]
    with pytest.raises(ValueError, match="unknown fact"):
        store.link("alice", "j3", facts=["ghost"])
    with pytest.raises(ValueError, match="unknown fact"):
        store.link("bob", "j3", facts=["f1"])  # links are owner-scoped
    assert store.list_facts("alice", job_id="j3") == []
    # The immutable row itself was never rewritten.
    assert store.get_fact("alice", "f1") == make_fact()


def test_calculation_reused_by_a_second_job_is_listed_under_both(store):
    calc = calculate("ratio", [make_fact("a"), make_fact("b", metric="ebitda")])
    assert store.save_calculation("alice", calc, job_id="j1") is True
    assert store.save_calculation("alice", calc, job_id="j2") is False
    assert [c.id for c in store.list_calculations("alice", job_id="j1")] == [calc.id]
    assert [c.id for c in store.list_calculations("alice", job_id="j2")] == [calc.id]
    assert len(store.list_calculations("alice")) == 1


def test_ids_are_stripped_on_read(store):
    store.add_snapshot("alice", make_snapshot())
    store.add_fact("alice", make_fact())
    calc = calculate("ratio", [make_fact("a"), make_fact("b", metric="ebitda")])
    store.save_calculation("alice", calc)
    assert store.get_fact("alice", " f1 ").id == "f1"
    assert store.get_snapshot("alice", " s1\n").id == "s1"
    assert store.get_calculation("alice", f" {calc.id} ").id == calc.id
    for bad in ("", "   ", None):
        with pytest.raises(ValueError, match="id is required"):
            store.get_fact("alice", bad)


def test_add_batch_is_atomic(store):
    store.add_fact("alice", make_fact("b", value="1", raw_value="1"))
    conflicting = make_fact("b", value="2", raw_value="2")
    with pytest.raises(ValueError, match="immutable"):
        store.add_batch("alice", [make_snapshot()], [make_fact("a"), conflicting], job_id="j1")
    assert store.get_fact("alice", "a") is None and store.get_snapshot("alice", "s1") is None
    assert store.list_facts("alice", job_id="j1") == []
    assert store.add_batch("alice", [make_snapshot()], [make_fact("a"), make_fact("c")], job_id="j1") == [True, True]
    assert [f.id for f in store.list_facts("alice", job_id="j1")] == ["a", "c"]


def test_list_filters(store):
    store.add_fact("alice", make_fact("a"), job_id="j1")
    store.add_fact("alice", make_fact("b", entity_id="INFY.NS"), job_id="j1")
    store.add_fact("alice", make_fact("c"), job_id="j2")
    assert [f.id for f in store.list_facts("alice")] == ["a", "b", "c"]
    assert [f.id for f in store.list_facts("alice", job_id="j1")] == ["a", "b"]
    assert [f.id for f in store.list_facts("alice", entity_id="INFY.NS")] == ["b"]
    assert [f.id for f in store.list_facts("alice", job_id="j2", entity_id="TCS.NS")] == ["c"]


def test_count_bounds(store, monkeypatch):
    monkeypatch.setattr(FactStore, "MAX_FACTS", 2)
    monkeypatch.setattr(FactStore, "MAX_CALCULATIONS", 1)
    store.add_fact("alice", make_fact("a"))
    store.add_fact("alice", make_fact("b"))
    with pytest.raises(ValueError, match="at most 2 facts per owner"):
        store.add_fact("alice", make_fact("c"))
    assert store.add_fact("alice", make_fact("a")) is False  # idempotent re-add is not blocked by the limit
    assert store.add_fact("bob", make_fact("c")) is True  # limits are per owner
    one = calculate("ratio", [make_fact("a"), make_fact("b", metric="ebitda")])
    two = calculate("ratio", [make_fact("a"), make_fact("c", metric="ebitda")])
    store.save_calculation("alice", one)
    with pytest.raises(ValueError, match="at most 1 calculations per owner"):
        store.save_calculation("alice", two)
    assert store.save_calculation("alice", one) is False


def test_string_and_payload_bounds(store):
    with pytest.raises(ValueError, match="longer than"):
        store.add_fact("alice", make_fact(raw_unit="x" * (FactStore.MAX_STRING + 1)))
    with pytest.raises(ValueError, match="longer than"):
        store.add_fact("alice", make_fact("i" * (FactStore.MAX_KEY + 1)))
    with pytest.raises(ValueError, match="owner"):
        store.add_fact("", make_fact())
    calc = calculate("ratio", [make_fact("a"), make_fact("b", metric="ebitda")])
    big = calc.model_copy(update={"warnings": ("w" * 1500,) * 60})  # each string is fine, the payload is not
    with pytest.raises(ValueError, match="payload exceeds"):
        store.save_calculation("alice", big)
    assert store.list_calculations("alice") == []


def test_confirmed_zero_and_missing_round_trip(store):
    zero = make_fact("zero", value="0", raw_value="0")
    missing = make_fact("missing", value=None, missing_reason="not disclosed", raw_value="")
    precise = make_fact("precise", value="1234.50", raw_value="1,234.50", scale="lakh")
    for fact in (zero, missing, precise):
        store.add_fact("alice", fact)
    got_zero, got_missing, got_precise = (store.get_fact("alice", i) for i in ("zero", "missing", "precise"))
    assert got_zero == zero and got_zero.value is not None and got_zero.value == 0
    assert got_zero.missing_reason is None
    assert got_missing == missing and got_missing.value is None
    assert got_missing.missing_reason == "not disclosed"
    assert got_precise == precise and str(got_precise.value) == "1234.50"
    assert got_precise.available_at is None


def test_aware_datetimes_round_trip(store):
    stamp = datetime(2025, 5, 10, 9, 30, tzinfo=UTC)
    snap = make_snapshot(published_at=stamp)
    store.add_snapshot("alice", snap)
    store.add_fact("alice", make_fact(available_at=stamp))
    assert store.get_snapshot("alice", "s1") == snap
    assert store.get_fact("alice", "f1").available_at == stamp


def test_calculation_idempotency_and_round_trip(store):
    calc = calculate("ratio", [make_fact("a"), make_fact("b", metric="ebitda", value="50", raw_value="50")],
                     as_of=None)
    assert store.save_calculation("alice", calc, job_id="j1") is True
    assert store.save_calculation("alice", calc, job_id="j1") is False
    assert store.save_calculation("alice", calc.model_dump(mode="json")) is False
    assert store.get_calculation("alice", calc.id) == calc
    assert [c.id for c in store.list_calculations("alice")] == [calc.id]
    assert [c.id for c in store.list_calculations("alice", job_id="j1")] == [calc.id]
    assert store.list_calculations("alice", job_id="other") == []
    changed = calc.model_copy(update={"value": "3"})
    with pytest.raises(ValueError, match="immutable"):
        store.save_calculation("alice", changed)  # same content-addressed id, different content


def test_corrupted_rows_raise_not_partial(store, tmp_path):
    store.add_fact("alice", make_fact("a"))
    store.add_fact("alice", make_fact("b"))
    connection = sqlite3.connect(tmp_path / "facts.sqlite3")
    connection.execute("UPDATE facts SET payload='{not json' WHERE id='a'")
    connection.execute("""UPDATE facts SET payload=replace(payload, '"value":"100"', '"value":"abc"') WHERE id='b'""")
    connection.commit()
    with pytest.raises(FactStoreError, match="corrupted fact row 'a'"):
        store.get_fact("alice", "a")
    with pytest.raises(FactStoreError, match="corrupted fact row 'b'"):
        store.get_fact("alice", "b")
    with pytest.raises(FactStoreError):
        store.list_facts("alice")  # one bad row fails the whole read; no partial list
    with pytest.raises(FactStoreError):
        store.add_fact("alice", make_fact("a"))  # cannot be treated as an idempotent re-add
    connection.close()


def test_payload_id_mismatch_is_corruption(store, tmp_path):
    store.add_fact("alice", make_fact("a"))
    connection = sqlite3.connect(tmp_path / "facts.sqlite3")
    connection.execute("UPDATE facts SET id='z' WHERE id='a'")
    connection.commit()
    connection.close()
    with pytest.raises(FactStoreError, match="payload id"):
        store.get_fact("alice", "z")


def test_no_filesystem_work_until_first_use(tmp_path):
    db = tmp_path / "nested" / "dir" / "facts.sqlite3"
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "QUANT_RESEARCH_DB": str(db), "PYTHONPATH": str(root)}
    # Import (and construct) in a clean interpreter: neither may touch the filesystem.
    subprocess.run([sys.executable, "-c", "import quant_brain.core.fact_store as m; m.FactStore()"],
                   check=True, env=env, cwd=tmp_path)
    assert not db.parent.exists()
    store = FactStore(db)
    assert not db.parent.exists()
    assert store.get_fact("alice", "f1") is None
    assert not db.parent.exists()
    store.add_snapshot("alice", {"id": "s", "provider": "synthetic", "retrieved_at": "2025-01-01T00:00:00Z"})
    assert db.exists()
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    connection = sqlite3.connect(db)
    tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"fact_snapshots", "facts", "fact_calculations"} <= tables
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    connection.close()


def test_default_path_matches_research_store(monkeypatch):
    from quant_brain.core.research_store import ResearchStore

    monkeypatch.delenv("QUANT_RESEARCH_DB", raising=False)
    assert FactStore().path == ResearchStore().path
    monkeypatch.setenv("QUANT_RESEARCH_DB", "/tmp/somewhere/x.sqlite3")
    assert FactStore().path == ResearchStore().path


def test_read_only_mcp_fact_lookup_does_not_create_or_change_store(tmp_path, monkeypatch):
    import asyncio
    import json
    from quant_brain.core import fact_runtime
    from quant_brain.core.fact_service import FactService
    from quant_brain.core.http_security import authenticated_owner
    from quant_brain.mcp.server import mcp
    monkeypatch.setenv('QUANT_READ_ONLY', '1')
    monkeypatch.setenv('QUANT_TELEMETRY_ENABLED', '0')
    path = tmp_path / 'missing' / 'facts.sqlite'
    store = FactStore(path)
    monkeypatch.setattr(fact_runtime, 'get_fact_service', lambda: FactService(store))
    token = authenticated_owner.set('alice')
    try:
        async def lookup():
            result = await mcp.call_tool('get_fact', {'fact_id': 'missing'})
            content = result[0] if isinstance(result, tuple) else result
            return json.loads(next(x.text for x in content if x.type == 'text'))
        assert asyncio.run(lookup())['code'] == 'insufficient_evidence'
        assert not path.parent.exists()
        path.parent.mkdir()
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE unrelated (id TEXT)')
            assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
        before = path.read_bytes()
        assert asyncio.run(lookup())['code'] == 'insufficient_evidence'
        assert store.list_facts('alice') == []
        assert store.invalid_facts('alice') == []
        assert path.read_bytes() == before
        with sqlite3.connect(path) as db:
            assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'delete'
    finally:
        authenticated_owner.reset(token)


def test_thesis_reads_do_not_initialize_absent_store(tmp_path, monkeypatch):
    from quant_brain.core.thesis_service import ThesisService
    from quant_brain.core.financial_facts import InsufficientEvidence
    monkeypatch.setenv('QUANT_READ_ONLY', '1')
    path = tmp_path / 'absent' / 'thesis.sqlite'
    service = ThesisService(path)
    assert service.list_theses('alice') == {'theses': []}
    with pytest.raises(InsufficientEvidence, match='thesis not found'):
        service.get_thesis('alice', 'missing')
    assert not path.parent.exists()
