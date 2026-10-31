"""Real SQL regression tests; set TEST_DATABASE_URL to a disposable Postgres DB.

Each test owns a randomly named schema and removes it afterward.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from uuid import uuid4

import pytest

from quant_brain.tools.trading import alerts


@pytest.fixture
def database(monkeypatch):
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_DATABASE_URL not configured")
    psycopg2 = pytest.importorskip("psycopg2")
    from psycopg2.extensions import make_dsn
    from psycopg2 import sql

    schema = "alerts_test_" + uuid4().hex
    admin = psycopg2.connect(dsn)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    scoped_dsn = make_dsn(dsn, options=f"-c search_path={schema}")
    monkeypatch.setenv("DATABASE_URL", scoped_dsn)
    monkeypatch.setattr(alerts, "_normalize_dsn", lambda value: value)
    try:
        yield scoped_dsn
    finally:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        admin.close()


def test_real_sql_owner_isolation_and_legacy_migration(database):
    import psycopg2

    conn = psycopg2.connect(database)
    conn.autocommit = True
    # An existing deployment's table has no owner column.
    old_schema = alerts._SCHEMA_SQL.split("ALTER TABLE")[0].replace("    owner_id        TEXT,\n", "").replace("    triggered_price DOUBLE PRECISION,\n    trigger_evidence JSONB", "    triggered_price DOUBLE PRECISION")
    with conn.cursor() as cur:
        cur.execute(old_schema)
        cur.execute("INSERT INTO price_alerts(ticker,direction,level) VALUES ('LEGACY','above',10)")
    conn.close()
    assert alerts._fetch_alerts("alice") == []
    # Repeated initialization is idempotent and preserves the unresolved old row.
    conn = alerts._connect()
    with conn.cursor() as cur:
        cur.execute("SELECT ticker, owner_id, trigger_evidence FROM price_alerts")
        assert cur.fetchall() == [("LEGACY", None, None)]
    conn.close()
    alert_id = alerts._insert_alert("alice", "AAPL", "above", 100, "private")
    assert len(alerts._fetch_alerts("alice")) == 1
    assert alerts._fetch_alerts("bob") == []
    assert not alerts._deactivate_alert("bob", alert_id)
    assert alerts._deactivate_alert("alice", alert_id)
    assert alerts._fetch_alerts("alice") == []


def test_real_sql_concurrent_trigger_claim_has_one_winner(database):
    alert_id = alerts._insert_alert("alice", "AAPL", "above", 100, None)
    evidence = {
        "market_timestamp": "2026-10-31T10:00:00Z", "fetched_at": "2026-10-31T10:00:02Z",
        "provider": "synthetic-test-source", "currency": "USD", "exchange_timezone": "America/New_York",
        "freshness_status": "fresh", "last_price": 110,
    }
    # Initialize schema before simultaneous polling, isolating the row claim.
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: alerts._deactivate_alert("alice", alert_id, 110, evidence), range(4)))
    assert results.count(True) == 1
    rows = alerts._fetch_alerts("alice", active_only=False)
    assert rows[0]["triggered_price"] == 110
    assert rows[0]["triggered_at"]
    assert rows[0]["trigger_evidence"] == evidence
    assert alerts._fetch_alerts("bob", active_only=False) == []


def test_real_sql_simultaneous_polls_return_one_trigger_with_evidence(database, monkeypatch):
    alert_id = alerts._insert_alert("alice", "AAPL", "above", 100, "synthetic fixture")
    barrier = Barrier(4)
    timestamp = datetime.now(timezone.utc).isoformat()
    batch = {
        "quotes": {"AAPL": {"last_price": 110, "market_timestamp": timestamp, "freshness_status": "fresh", "currency": "USD", "exchange_timezone": "America/New_York"}},
        "market_timestamp": timestamp, "fetched_at": timestamp,
        "freshness_status": "fresh", "provider": "synthetic-test-source",
        "currency": "USD", "exchange_timezone": "America/New_York",
    }
    def quote(tickers):
        barrier.wait(timeout=10)
        return batch
    monkeypatch.setattr(alerts, "get_quotes", quote)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: alerts.manage_alert("check", owner_id="alice"), range(4)))
    assert all("error" not in result for result in results)
    triggers = [trigger for result in results for trigger in result["triggered"]]
    assert len(triggers) == 1
    assert triggers[0]["alert_id"] == alert_id
    stored = alerts._fetch_alerts("alice", active_only=False)[0]
    assert stored["active"] is False
    assert stored["trigger_evidence"] == triggers[0]["trigger_evidence"]
    assert stored["trigger_evidence"]["market_timestamp"] == timestamp
    assert alerts._fetch_alerts("bob", active_only=False) == []
