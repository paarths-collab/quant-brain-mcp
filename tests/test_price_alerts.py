"""Tests for the price_alert tool (set / list / delete / check).

Storage is a thin SQL layer (Supabase Postgres via DATABASE_URL) mocked out
here; these tests pin the LOGIC: validation, trigger comparison, one-shot
semantics, and graceful degradation when no database is configured.
"""

from unittest.mock import patch
from datetime import datetime, timezone

import pytest

from quant_brain.tools.trading import alerts


def manage(*args, **kwargs):
    kwargs.setdefault("owner_id", "test-user")
    return alerts.manage_alert(*args, **kwargs)


@pytest.fixture(autouse=True)
def _fake_store(monkeypatch):
    """Replace SQL and freeze evaluation time; timestamps are synthetic fixtures."""
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 8, 16, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(alerts, "datetime", FrozenDatetime)
    rows: list[dict] = []
    counter = {"id": 0}

    def fake_insert(owner_id, ticker, direction, level, note):
        counter["id"] += 1
        row = {
            "id": counter["id"],
            "owner_id": owner_id,
            "ticker": ticker,
            "direction": direction,
            "level": level,
            "note": note,
            "active": True,
            "triggered_at": None,
            "triggered_price": None,
            "trigger_evidence": None,
        }
        rows.append(row)
        return counter["id"]

    def fake_fetch(owner_id, active_only=True):
        return [dict(r) for r in rows if r["owner_id"] == owner_id and (r["active"] or not active_only)]

    def fake_deactivate(owner_id, alert_id, triggered_price=None, trigger_evidence=None):
        for r in rows:
            if r["id"] == alert_id and r["owner_id"] == owner_id and r["active"]:
                r["active"] = False
                if triggered_price is not None:
                    r["triggered_at"] = "2026-08-16T12:00:00Z"
                    r["triggered_price"] = triggered_price
                    r["trigger_evidence"] = trigger_evidence
                return True
        return False

    monkeypatch.setattr(alerts, "_insert_alert", fake_insert)
    monkeypatch.setattr(alerts, "_fetch_alerts", fake_fetch)
    monkeypatch.setattr(alerts, "_deactivate_alert", fake_deactivate)
    monkeypatch.setattr(alerts, "_db_available", lambda: True)
    return rows


def _quote_stub(prices: dict):
    def fake(tickers):
        return {
            "quotes": {
                t: ({"last_price": prices[t], "market_timestamp": "2026-08-16T11:59:00+00:00", "freshness_status": "fresh", "currency": "USD", "exchange_timezone": "America/New_York"} if t in prices else {"error": "no data"})
                for t in tickers
            },
            "as_of": "2026-08-16T12:00:00+00:00",
            "fetched_at": "2026-08-16T12:00:00+00:00",
            "market_timestamp": "2026-08-16T11:59:00+00:00",
            "freshness_status": "fresh",
            "provider": "synthetic-test-source", "currency": "USD", "exchange_timezone": "America/New_York",
        }

    return fake


# ------------------------------- set -------------------------------


def test_set_alert_stores_and_returns_id(_fake_store):
    result = manage("set", ticker="RELIANCE.NS", level=1270.0, direction="below")
    assert result["alert_id"] == 1
    assert result["ticker"] == "RELIANCE.NS"
    assert "watch" in result["status"].lower() or "set" in result["status"].lower()


def test_set_rejects_bad_direction(_fake_store):
    result = manage("set", ticker="AAPL", level=100, direction="sideways")
    assert "error" in result


def test_set_rejects_missing_level(_fake_store):
    result = manage("set", ticker="AAPL", direction="above")
    assert "error" in result


def test_set_normalizes_ticker(_fake_store):
    result = manage("set", ticker=" reliance.ns ", level=1350, direction="above")
    assert result["ticker"] == "RELIANCE.NS"


# ------------------------------- list / delete -------------------------------


def test_list_shows_active_alerts(_fake_store):
    manage("set", ticker="AAPL", level=300, direction="below")
    manage("set", ticker="TCS.NS", level=2500, direction="above")
    result = manage("list")
    assert len(result["alerts"]) == 2


def test_delete_removes_alert(_fake_store):
    r = manage("set", ticker="AAPL", level=300, direction="below")
    result = manage("delete", alert_id=r["alert_id"])
    assert result["deleted"] is True
    assert manage("list")["alerts"] == []


def test_delete_unknown_id_is_clean_error(_fake_store):
    result = manage("delete", alert_id=999)
    assert "error" in result


# ------------------------------- check -------------------------------


def test_check_fires_below_alert_when_price_crosses(_fake_store):
    manage("set", ticker="RELIANCE.NS", level=1270, direction="below")
    with patch.object(alerts, "get_quotes", _quote_stub({"RELIANCE.NS": 1268.0})):
        result = manage("check")
    assert len(result["triggered"]) == 1
    t = result["triggered"][0]
    assert t["ticker"] == "RELIANCE.NS"
    assert t["current_price"] == 1268.0
    assert t["level"] == 1270


def test_check_does_not_fire_when_price_on_safe_side(_fake_store):
    manage("set", ticker="RELIANCE.NS", level=1270, direction="below")
    with patch.object(alerts, "get_quotes", _quote_stub({"RELIANCE.NS": 1310.0})):
        result = manage("check")
    assert result["triggered"] == []
    assert result["still_watching"] == 1


def test_check_fires_above_alert(_fake_store):
    manage("set", ticker="TCS.NS", level=2400, direction="above")
    with patch.object(alerts, "get_quotes", _quote_stub({"TCS.NS": 2450.0})):
        result = manage("check")
    assert len(result["triggered"]) == 1


def test_triggered_alert_is_one_shot(_fake_store):
    manage("set", ticker="AAPL", level=300, direction="above")
    with patch.object(alerts, "get_quotes", _quote_stub({"AAPL": 310.0})):
        first = manage("check")
        second = manage("check")
    assert len(first["triggered"]) == 1
    assert second["triggered"] == []


def test_check_with_unfetchable_ticker_keeps_alert_active(_fake_store):
    manage("set", ticker="DELISTED.NS", level=100, direction="below")
    with patch.object(alerts, "get_quotes", _quote_stub({})):
        result = manage("check")
    assert result["triggered"] == []
    assert result["still_watching"] == 1  # not silently dropped


def test_check_with_no_alerts_is_quiet(_fake_store):
    with patch.object(alerts, "get_quotes", _quote_stub({})):
        result = manage("check")
    assert result["triggered"] == []
    assert result["still_watching"] == 0


# ------------------------------- degradation -------------------------------


def test_no_database_is_clean_error(monkeypatch):
    monkeypatch.setattr(alerts, "_db_available", lambda: False)
    result = manage("set", ticker="AAPL", level=100, direction="below")
    assert "error" in result
    assert "DATABASE_URL" in result["error"]


def test_unknown_action_is_clean_error(_fake_store):
    result = manage("snooze")
    assert "error" in result


@pytest.mark.parametrize("owner", [None, "", "   "])
def test_missing_identity_fails_closed(owner):
    assert "Authenticated" in alerts.manage_alert("list", owner_id=owner)["error"]


@pytest.mark.parametrize("level", [float("nan"), float("inf"), -float("inf"), 0, -1])
def test_invalid_price_levels(level):
    assert "error" in manage("set", ticker="AAPL", level=level, direction="above")


def test_owner_cannot_list_delete_or_check_another_users_alerts():
    row = manage("set", ticker="AAPL", level=100, direction="above", owner_id="alice")
    assert manage("list", owner_id="bob")["alerts"] == []
    assert "error" in manage("delete", alert_id=row["alert_id"], owner_id="bob")
    with patch.object(alerts, "get_quotes", _quote_stub({"AAPL": 110})):
        assert manage("check", owner_id="bob")["triggered"] == []
        assert len(manage("check", owner_id="alice")["triggered"]) == 1


def test_losing_concurrent_poll_does_not_report_trigger(monkeypatch):
    manage("set", ticker="AAPL", level=100, direction="above")
    monkeypatch.setattr(alerts, "_deactivate_alert", lambda *a, **kw: False)
    with patch.object(alerts, "get_quotes", _quote_stub({"AAPL": 110})):
        assert manage("check")["triggered"] == []


@pytest.mark.parametrize("price", [float("nan"), float("inf"), -1, "broken"])
def test_invalid_quote_keeps_watching(price):
    manage("set", ticker="AAPL", level=100, direction="above")
    with patch.object(alerts, "get_quotes", _quote_stub({"AAPL": price})):
        result = manage("check")
    assert result["triggered"] == []
    assert result["still_watching"] == 1


def test_storage_errors_do_not_leak_credentials(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("postgres://secret:password@private-host")
    monkeypatch.setattr(alerts, "_fetch_alerts", fail)
    result = manage("list")
    assert "secret" not in str(result)
    assert "error" in result


@pytest.mark.parametrize("alert_id", [True, 1.9, -1, 0, float("inf"), None])
def test_delete_rejects_invalid_ids(alert_id):
    assert "error" in manage("delete", alert_id=alert_id)


@pytest.mark.parametrize("field,value,reason", [
    ("market_timestamp", None, "invalid_or_missing_observation_time"),
    ("market_timestamp", "not-a-time", "invalid_or_missing_observation_time"),
    ("market_timestamp", "2026-08-16T11:59:00", "invalid_or_missing_observation_time"),
    ("market_timestamp", "2026-08-16T12:00:01Z", "future_timestamp"),
    ("fetched_at", None, "invalid_or_missing_retrieval_time"),
    ("fetched_at", "2026-08-16T12:00:01Z", "future_timestamp"),
    ("fetched_at", "2026-08-16T11:58:00Z", "observation_after_retrieval"),
    ("market_timestamp", "2026-08-16T11:54:59Z", "stale_observation"),
    ("freshness_status", "unknown", "freshness_not_eligible"),
    ("freshness_status", "stale", "freshness_not_eligible"),
    ("freshness_status", "delayed", "freshness_not_eligible"),
    ("provider", None, "invalid_or_missing_provider"),
    ("currency", "", "invalid_or_missing_currency"),
    ("exchange_timezone", " ", "invalid_or_missing_exchange_timezone"),
])
def test_ineligible_observation_remains_active_and_explicitly_unevaluated(field, value, reason):
    manage("set", ticker="AAPL", level=100, direction="above")
    batch = _quote_stub({"AAPL": 110})(["AAPL"])
    # Per-quote unknown/invalid metadata must override even fresh batch metadata.
    batch["quotes"]["AAPL"][field] = value
    with patch.object(alerts, "get_quotes", return_value=batch):
        result = manage("check")
    assert result["triggered"] == []
    assert result["still_watching"] == 1
    assert result["unevaluated"][0]["reason"] == reason
    assert manage("list")["alerts"][0]["active"] is True


def test_freshness_boundary_and_evidence_are_retained(_fake_store):
    manage("set", ticker="AAPL", level=100, direction="above")
    batch = _quote_stub({"AAPL": 100})(["AAPL"])
    batch["quotes"]["AAPL"]["market_timestamp"] = "2026-08-16T07:55:00-04:00"  # exactly 300 seconds
    with patch.object(alerts, "get_quotes", return_value=batch):
        result = manage("check")
    evidence = result["triggered"][0]["trigger_evidence"]
    assert evidence["last_price"] == 100
    assert evidence["market_timestamp"] == "2026-08-16T07:55:00-04:00"
    assert evidence["fetched_at"] == batch["fetched_at"]
    assert evidence["provider"] == "synthetic-test-source"
    assert evidence["currency"] == "USD"
    assert _fake_store[0]["trigger_evidence"] == evidence
    assert result["observation_policy"]["max_observation_age_seconds"] == 300


def test_current_fast_info_unknown_contract_never_consumes_alert():
    manage("set", ticker="AAPL", level=100, direction="above")
    batch = _quote_stub({"AAPL": 110})(["AAPL"])
    batch["quotes"]["AAPL"].update(market_timestamp=None, freshness_status="unknown")
    with patch.object(alerts, "get_quotes", return_value=batch):
        assert manage("check")["unevaluated"][0]["reason"] == "invalid_or_missing_observation_time"
        assert len(manage("list")["alerts"]) == 1


def test_batch_observation_does_not_attest_individual_quote():
    manage("set", ticker="AAPL", level=100, direction="above")
    batch = _quote_stub({"AAPL": 110})(["AAPL"])
    batch["quotes"]["AAPL"] = {"last_price": 110}
    with patch.object(alerts, "get_quotes", return_value=batch):
        result = manage("check")
    assert not result["triggered"] and result["still_watching"] == 1
    assert result["unevaluated"][0]["reason"] == "invalid_or_missing_observation_time"
