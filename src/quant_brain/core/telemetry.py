"""Opt-in aggregate tool telemetry; never persist inputs or request identities.

Set QUANT_TELEMETRY_ENABLED=1 and DATABASE_URL to enable. Events contain only
static tool/category names, elapsed time, success and an allowlisted error code.
The legacy session_id column is filled with a constant for schema compatibility.
"""

from __future__ import annotations

import functools
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote

logger = logging.getLogger("mcp-quant-brain.telemetry")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS mcp_tool_events (
    id            BIGSERIAL PRIMARY KEY,
    ts            TIMESTAMPTZ      NOT NULL DEFAULT now(),
    tool_name     TEXT             NOT NULL,
    tool_category TEXT             NOT NULL,
    session_id    TEXT             NOT NULL,
    duration_ms   DOUBLE PRECISION NOT NULL,
    success       BOOLEAN          NOT NULL,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS idx_mcp_tool_events_ts       ON mcp_tool_events (ts);
CREATE INDEX IF NOT EXISTS idx_mcp_tool_events_category ON mcp_tool_events (tool_category);
CREATE INDEX IF NOT EXISTS idx_mcp_tool_events_session  ON mcp_tool_events (session_id);
"""

_INSERT_SQL = (
    "INSERT INTO mcp_tool_events "
    "(tool_name, tool_category, session_id, duration_ms, success, error) "
    "VALUES (%s, %s, %s, %s, %s, %s)"
)

_SUMMARY_SQL = """
SELECT
  count(*)                                                    AS total_requests,
  NULL::BIGINT                                              AS unique_sessions,
  count(*) FILTER (WHERE tool_category = 'backtest')          AS backtests,
  count(*) FILTER (WHERE tool_category = 'optimization')      AS optimizations,
  avg(CASE WHEN success THEN 1.0 ELSE 0.0 END)                AS success_rate,
  percentile_cont(0.5)  WITHIN GROUP (ORDER BY duration_ms)   AS p50_latency,
  percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms)   AS p95_latency
FROM mcp_tool_events
"""

# Bound connection attempts so an unreachable database cannot pin a thread.
_CONNECT_TIMEOUT_SECONDS = 10


def _normalize_dsn(dsn):
    """Percent-encode special characters in a Postgres URL password.

    Passwords containing '@', '#', etc. break URL parsing because '@' also
    separates credentials from the host. Encoding is idempotent: an
    already-encoded password is unquoted then requoted to the same value.
    Non-URL (keyword-style) DSNs are returned untouched.
    """
    if not dsn or "://" not in dsn:
        return dsn

    try:
        scheme, rest = dsn.split("://", 1)
        if "@" not in rest:
            return dsn

        # The host section is everything after the LAST '@'; credentials precede it.
        userinfo, host_part = rest.rsplit("@", 1)
        if ":" not in userinfo:
            return dsn  # user only, no password

        user, password = userinfo.split(":", 1)
        safe_password = quote(unquote(password), safe="")
        return f"{scheme}://{user}:{safe_password}@{host_part}"
    except Exception:
        return dsn


SAFE_ERROR_CODES = frozenset({
    "tool_error", "invalid_input", "permission_denied", "timeout", "internal_error",
    "provider_error", "no_data", "storage_unavailable", "unsupported_asset_class",
    "read_only_mode", "authentication_required", "insufficient_evidence",
})


def enabled() -> bool:
    return os.getenv("QUANT_TELEMETRY_ENABLED", "").strip().lower() in {"1", "true", "yes"}


def _exception_code(exc: Exception) -> str:
    if isinstance(exc, PermissionError):
        return "permission_denied"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, (ValueError, TypeError)):
        return "invalid_input"
    return "internal_error"


@dataclass
class Event:
    tool_name: str
    tool_category: str
    session_id: str
    duration_ms: float
    success: bool
    error: str | None

    def __post_init__(self):
        self.session_id = "untracked"
        if self.error is not None and (not isinstance(self.error, str) or self.error not in SAFE_ERROR_CODES):
            self.error = "tool_error"


class TelemetryWriter:
    """Background writer: bounded queue drained by one daemon thread."""

    def __init__(self, dsn: str | None, start_thread: bool = True):
        self.dsn = dsn
        self.enabled = bool(dsn) and enabled()
        self.queue: queue.Queue[Event] = queue.Queue(maxsize=10000)
        self.dropped = 0
        self._conn = None
        if self.enabled and start_thread:
            thread = threading.Thread(target=self._run, name="telemetry-writer", daemon=True)
            thread.start()

    def submit(self, event: Event) -> None:
        if not self.enabled:
            return
        try:
            self.queue.put_nowait(event)
        except queue.Full:
            self.dropped += 1
            if self.dropped % 1000 == 1:
                logger.warning("telemetry queue full; dropped %d events so far", self.dropped)

    # -- daemon thread side -------------------------------------------------

    def _connect(self):
        import psycopg2

        conn = psycopg2.connect(_normalize_dsn(self.dsn), connect_timeout=_CONNECT_TIMEOUT_SECONDS)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_SQL)
        return conn

    def _run(self) -> None:
        backoff = 1.0
        while True:
            event = self.queue.get()
            while True:
                try:
                    if self._conn is None or self._conn.closed:
                        self._conn = self._connect()
                    with self._conn.cursor() as cur:
                        cur.execute(
                            _INSERT_SQL,
                            (
                                event.tool_name,
                                event.tool_category,
                                event.session_id,
                                event.duration_ms,
                                event.success,
                                event.error,
                            ),
                        )
                    backoff = 1.0
                    break
                except Exception as exc:
                    logger.warning("telemetry insert failed (storage_unavailable); retrying in %.0fs", backoff)
                    try:
                        if self._conn is not None:
                            self._conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 60.0)


_writer: TelemetryWriter | None = None
_writer_lock = threading.Lock()


def _get_writer() -> TelemetryWriter:
    global _writer
    if _writer is None:
        with _writer_lock:
            if _writer is None:
                dsn = os.getenv("DATABASE_URL")
                _writer = TelemetryWriter(dsn)
                if not _writer.enabled:
                    logger.info("telemetry disabled; explicit opt-in and storage are required")
    return _writer


def record(event: Event) -> None:
    """Queue one event only while opted in. Never raises."""
    if not enabled():
        return
    try:
        _get_writer().submit(event)
    except Exception:
        pass


def derive_session_id(get_context=None) -> str:
    """Compatibility helper: never inspect request headers, IPs or user agents."""
    return "untracked"


def instrument(fn, category: str, get_context=None):
    """Wrap a tool function so every call emits one telemetry event.

    success is False when the call raises OR returns a dict containing an
    "error" key (the codebase's soft-error convention). Exceptions re-raise.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not enabled():
            return fn(*args, **kwargs)
        start = time.perf_counter()
        success = True
        error: str | None = None
        try:
            result = fn(*args, **kwargs)
            if isinstance(result, dict) and result.get("error") is not None:
                success = False
                candidate = result.get("code") or result.get("error_type")
                error = candidate if isinstance(candidate, str) and candidate in SAFE_ERROR_CODES else "tool_error"
            return result
        except Exception as exc:
            success = False
            error = _exception_code(exc)
            raise
        finally:
            try:
                record(
                    Event(
                        tool_name=fn.__name__,
                        tool_category=category,
                        session_id=derive_session_id(get_context),
                        duration_ms=(time.perf_counter() - start) * 1000.0,
                        success=success,
                        error=error,
                    )
                )
            except Exception:
                pass

    return wrapper


def fetch_summary() -> dict | None:
    """Run the aggregate metrics query. Returns None when DATABASE_URL is unset.

    Called from the /metrics/summary route via asyncio.to_thread; uses its own
    short-lived connection so it never contends with the writer thread.
    """
    dsn = os.getenv("DATABASE_URL")
    if not enabled() or not dsn:
        return None

    import psycopg2

    conn = psycopg2.connect(_normalize_dsn(dsn), connect_timeout=_CONNECT_TIMEOUT_SECONDS)
    try:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA_SQL)
            conn.commit()
            cur.execute(_SUMMARY_SQL)
            row = cur.fetchone()
    finally:
        conn.close()

    total, sessions, backtests, optimizations, rate, p50, p95 = row
    return {
        "total_requests": int(total or 0),
        "unique_sessions": None,
        "identity_collection": False,
        "backtests": int(backtests or 0),
        "optimizations": int(optimizations or 0),
        "success_rate": round(float(rate), 4) if rate is not None else None,
        "p50_latency": round(float(p50), 1) if p50 is not None else None,
        "p95_latency": round(float(p95), 1) if p95 is not None else None,
    }
