"""Persistent price alerts: set a level once, poll cheaply, fire once.

Architecture note: MCP is request/response -- a server cannot push a message
into Claude. Alerts therefore live server-side in Postgres (surviving service
restarts) and a scheduled Claude task polls `check` on a cadence, speaking up
only when something fired. The server is the memory; the scheduled task is
the messenger.

Alerts are ONE-SHOT: once triggered they deactivate, so a level that keeps
being crossed does not spam every poll.
"""

from __future__ import annotations

import os
import math
import logging
from datetime import datetime, timezone

from quant_brain.core.symbols import UNSUPPORTED_ASSET_CLASS, is_crypto_symbol
from quant_brain.core.telemetry import _normalize_dsn
from quant_brain.tools.trading.quotes import get_quotes

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS price_alerts (
    id              BIGSERIAL PRIMARY KEY,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    owner_id        TEXT,
    ticker          TEXT NOT NULL,
    direction       TEXT NOT NULL CHECK (direction IN ('above', 'below')),
    level           DOUBLE PRECISION NOT NULL,
    note            TEXT,
    active          BOOLEAN NOT NULL DEFAULT TRUE,
    triggered_at    TIMESTAMPTZ,
    triggered_price DOUBLE PRECISION,
    trigger_evidence JSONB
);
ALTER TABLE price_alerts ADD COLUMN IF NOT EXISTS owner_id TEXT;
ALTER TABLE price_alerts ADD COLUMN IF NOT EXISTS trigger_evidence JSONB;
CREATE INDEX IF NOT EXISTS idx_price_alerts_owner_active ON price_alerts (owner_id, active);
"""


def _db_available() -> bool:
    return bool(os.getenv("DATABASE_URL"))


def _connect():
    import psycopg2

    conn = psycopg2.connect(_normalize_dsn(os.getenv("DATABASE_URL")), connect_timeout=10)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_SQL)
    except Exception:
        conn.close()
        raise
    return conn


def _insert_alert(owner_id: str, ticker: str, direction: str, level: float, note: str | None) -> int:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO price_alerts (owner_id, ticker, direction, level, note) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (owner_id, ticker, direction, level, note),
            )
            return int(cur.fetchone()[0])
    finally:
        conn.close()


def _fetch_alerts(owner_id: str, active_only: bool = True) -> list[dict]:
    conn = _connect()
    try:
        with conn.cursor() as cur:
            query = (
                "SELECT id, ticker, direction, level, note, active, triggered_at, triggered_price, trigger_evidence "
                "FROM price_alerts WHERE owner_id = %s"
            )
            if active_only:
                query += " AND active"
            query += " ORDER BY id"
            cur.execute(query, (owner_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    return [
        {
            "id": r[0],
            "ticker": r[1],
            "direction": r[2],
            "level": r[3],
            "note": r[4],
            "active": r[5],
            "triggered_at": r[6].isoformat() if r[6] else None,
            "triggered_price": r[7],
            "trigger_evidence": r[8],
        }
        for r in rows
    ]


def _deactivate_alert(
    owner_id: str, alert_id: int, triggered_price: float | None = None,
    trigger_evidence: dict | None = None,
) -> bool:
    from psycopg2.extras import Json

    conn = _connect()
    try:
        with conn.cursor() as cur:
            if triggered_price is not None:
                cur.execute(
                    "UPDATE price_alerts SET active = FALSE, triggered_at = now(), "
                    "triggered_price = %s, trigger_evidence = %s "
                    "WHERE id = %s AND owner_id = %s AND active",
                    (triggered_price, Json(trigger_evidence) if trigger_evidence is not None else None, alert_id, owner_id),
                )
            else:
                cur.execute(
                    "UPDATE price_alerts SET active = FALSE WHERE id = %s AND owner_id = %s AND active",
                    (alert_id, owner_id),
                )
            return cur.rowcount > 0
    finally:
        conn.close()


def manage_alert(
    action: str,
    ticker: str | None = None,
    level: float | None = None,
    direction: str | None = None,
    alert_id: int | None = None,
    note: str | None = None,
    *,
    owner_id: str | None = None,
) -> dict:
    """Set, list, delete, or check price alerts. See the MCP tool docstring."""
    if not isinstance(owner_id, str) or not owner_id.strip():
        return {"error": "Authenticated identity is required for price alerts."}
    action = str(action).strip().lower()
    if action not in {"set", "list", "delete", "check"}:
        return {"error": f"Unknown action '{action}'. Use 'set', 'list', 'delete', or 'check'."}

    if not _db_available():
        return {
            "error": (
                "Price alerts require persistent storage but DATABASE_URL is not "
                "configured on the server."
            )
        }

    try:
        if action == "set":
            return _do_set(owner_id, ticker, level, direction, note)
        if action == "list":
            return {"alerts": _fetch_alerts(owner_id, active_only=True)}
        if action == "delete":
            return _do_delete(owner_id, alert_id)
        return _do_check(owner_id)
    except Exception:
        logging.getLogger(__name__).warning("Alert storage operation failed")
        return {"error": "Alert storage is temporarily unavailable. Please retry."}


def _do_set(owner_id, ticker, level, direction, note) -> dict:
    symbol = str(ticker or "").strip().upper()
    if not symbol:
        return {"error": "Provide a ticker symbol."}
    direction = str(direction or "").strip().lower()
    if direction not in {"above", "below"}:
        return {"error": "direction must be 'above' or 'below'."}
    try:
        level = float(level)
    except (TypeError, ValueError):
        return {"error": "Provide a numeric price level."}
    if not math.isfinite(level) or level <= 0:
        return {"error": "Price level must be finite and positive."}

    new_id = _insert_alert(owner_id, symbol, direction, level, note)
    return {
        "alert_id": new_id,
        "ticker": symbol,
        "direction": direction,
        "level": level,
        "status": (
            f"Watching {symbol}: will fire once when price moves {direction} {level}. "
            "Alerts are one-shot and require a scheduled task polling action='check'."
        ),
    }


def _do_delete(owner_id, alert_id) -> dict:
    try:
        if isinstance(alert_id, bool) or str(alert_id).strip() != str(int(alert_id)) or int(alert_id) <= 0:
            raise ValueError("Invalid alert id")
        alert_id = int(alert_id)
    except (TypeError, ValueError, OverflowError):
        return {"error": "Provide a numeric alert_id (see action='list')."}
    if _deactivate_alert(owner_id, alert_id):
        return {"deleted": True, "alert_id": alert_id}
    return {"error": f"No active alert with id {alert_id}."}


# A strict consumer policy, not a claim that the current provider is live.
# Both timestamps must be aware, ordered, and no more than five minutes old.
# Delayed observations are intentionally ineligible even inside that age bound.
# No exchange calendar/session inference is made: a recent, source-timestamped
# observation may be evaluated in any session; previous-session carry is not used.
ALERT_MAX_AGE_SECONDS = 300
ALERT_OBSERVATION_POLICY = {
    "version": "timestamped_fresh_v1",
    "max_observation_age_seconds": ALERT_MAX_AGE_SECONDS,
    "max_retrieval_age_seconds": ALERT_MAX_AGE_SECONDS,
    "accepted_freshness_statuses": ["fresh"],
    "required_source_fields": ["provider", "currency", "exchange_timezone"],
    "delayed_observations": "unevaluated",
    "unknown_observation_or_retrieval_time": "unevaluated",
    "future_timestamps": "unevaluated",
    "session_policy": "No session inference or previous-session carry; only recent source-timestamped observations.",
}


def _timestamp(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _quote_eligibility(quote: dict, batch: dict, now: datetime) -> tuple[str | None, dict]:
    # Observation identity/freshness must belong to this quote, never another batch member.
    evidence = {key: quote.get(key, batch.get(key)) for key in (
        "market_timestamp", "fetched_at", "freshness_status", "provider",
        "source", "exchange", "exchange_timezone", "currency", "market",
        "session", "data_delay_note", "error",
    )}
    for key in ("market_timestamp", "freshness_status", "currency", "exchange_timezone"):
        evidence[key] = quote.get(key)
    evidence["evaluated_at"] = now.isoformat()
    evidence["policy_version"] = ALERT_OBSERVATION_POLICY["version"]
    try:
        price = float(quote.get("last_price"))
    except (TypeError, ValueError, OverflowError):
        price = float("nan")
    if isinstance(quote.get("last_price"), bool) or not math.isfinite(price) or price <= 0:
        return "invalid_or_missing_price", evidence
    evidence["last_price"] = price
    observed = _timestamp(evidence["market_timestamp"])
    retrieved = _timestamp(evidence["fetched_at"])
    if observed is None:
        return "invalid_or_missing_observation_time", evidence
    if retrieved is None:
        return "invalid_or_missing_retrieval_time", evidence
    if observed > now or retrieved > now:
        return "future_timestamp", evidence
    if observed > retrieved:
        return "observation_after_retrieval", evidence
    if (now - observed).total_seconds() > ALERT_MAX_AGE_SECONDS:
        return "stale_observation", evidence
    if (now - retrieved).total_seconds() > ALERT_MAX_AGE_SECONDS:
        return "stale_retrieval", evidence
    if evidence["freshness_status"] != "fresh":
        return "freshness_not_eligible", evidence
    for field in ALERT_OBSERVATION_POLICY["required_source_fields"]:
        if not isinstance(evidence[field], str) or not evidence[field].strip():
            return "invalid_or_missing_" + field, evidence
    return None, evidence


def _do_check(owner_id) -> dict:
    active = _fetch_alerts(owner_id, active_only=True)
    now = datetime.now(timezone.utc)
    result = {
        "triggered": [], "still_watching": 0, "unsupported": [],
        "unevaluated": [], "as_of": now.isoformat(),
        "observation_policy": dict(ALERT_OBSERVATION_POLICY),
    }
    if not active:
        return result

    # Unsupported historical records remain active, but are never fetched.
    unsupported = [a for a in active if is_crypto_symbol(a["ticker"])]
    active = [a for a in active if not is_crypto_symbol(a["ticker"])]
    result["unsupported"] = [
        {"alert_id": a["id"], "ticker": a["ticker"], "code": UNSUPPORTED_ASSET_CLASS}
        for a in unsupported
    ]
    result["still_watching"] = len(unsupported)
    if not active:
        return result
    quote_result = get_quotes(sorted({a["ticker"] for a in active}))
    # Evaluate age after retrieval completes, not before a potentially slow fetch.
    now = datetime.now(timezone.utc)
    result["as_of"] = now.isoformat()
    quotes = quote_result.get("quotes", {})
    for alert in active:
        quote = quotes.get(alert["ticker"], {})
        reason, evidence = _quote_eligibility(quote, quote_result, now)
        if reason:
            result["still_watching"] += 1
            result["unevaluated"].append({
                "alert_id": alert["id"], "ticker": alert["ticker"],
                "reason": reason, "observation": evidence,
            })
            continue
        price = evidence["last_price"]
        fired = (alert["direction"] == "below" and price <= alert["level"]) or (
            alert["direction"] == "above" and price >= alert["level"]
        )
        if fired:
            if not _deactivate_alert(owner_id, alert["id"], triggered_price=price, trigger_evidence=evidence):
                continue  # Another poll or deletion claimed this alert first.
            result["triggered"].append({
                "alert_id": alert["id"], "ticker": alert["ticker"],
                "direction": alert["direction"], "level": alert["level"],
                "current_price": price, "note": alert["note"],
                "trigger_evidence": evidence,
            })
        else:
            result["still_watching"] += 1
    return result
