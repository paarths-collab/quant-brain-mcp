"""Tests for telemetry instrumentation, session derivation, and the writer."""

import inspect
import queue
import time
from unittest.mock import MagicMock, patch

import pytest

from quant_brain.core import telemetry
from quant_brain.core.telemetry import Event, derive_session_id, instrument


@pytest.fixture(autouse=True)
def _reset_writer(monkeypatch):
    """Each test gets a fresh, disabled writer unless it opts in."""
    monkeypatch.setattr(telemetry, "_writer", None)
    monkeypatch.setenv("QUANT_TELEMETRY_ENABLED", "1")
    yield
    monkeypatch.setattr(telemetry, "_writer", None)


def _sample_tool(ticker: str, amount: float = 10000) -> dict:
    """Sample docstring preserved."""
    return {"ok": ticker, "amount": amount}


def test_instrument_preserves_name_doc_and_signature():
    wrapped = instrument(_sample_tool, "backtest")
    assert wrapped.__name__ == "_sample_tool"
    assert "Sample docstring" in wrapped.__doc__
    assert str(inspect.signature(wrapped)) == str(inspect.signature(_sample_tool))


def test_instrument_records_success_event():
    events = []
    with patch.object(telemetry, "record", events.append):
        result = instrument(_sample_tool, "backtest")("AAPL")
    assert result == {"ok": "AAPL", "amount": 10000}
    assert len(events) == 1
    ev = events[0]
    assert ev.tool_name == "_sample_tool"
    assert ev.tool_category == "backtest"
    assert ev.success is True
    assert ev.error is None
    assert ev.duration_ms >= 0


def test_instrument_soft_error_dict_counts_as_failure():
    def soft_fail(ticker: str) -> dict:
        return {"error": "no data"}

    events = []
    with patch.object(telemetry, "record", events.append):
        result = instrument(soft_fail, "indicator")("BAD")
    assert result == {"error": "no data"}
    assert events[0].success is False
    assert events[0].error == "tool_error"


def test_null_error_field_is_successful_status_not_a_failure():
    events = []
    with patch.object(telemetry, "record", events.append):
        instrument(lambda: {"status": "completed", "error": None}, "research")()
    assert events[0].success is True and events[0].error is None


def test_instrument_exception_recorded_and_reraised():
    def hard_fail(ticker: str) -> dict:
        raise ValueError("boom")

    events = []
    with patch.object(telemetry, "record", events.append):
        with pytest.raises(ValueError, match="boom"):
            instrument(hard_fail, "indicator")("BAD")
    assert events[0].success is False
    assert events[0].error == "invalid_input"


def test_instrument_survives_broken_record():
    def broken_record(_ev):
        raise RuntimeError("telemetry down")

    with patch.object(telemetry, "record", broken_record):
        assert instrument(_sample_tool, "backtest")("AAPL")["ok"] == "AAPL"


def test_derive_session_id_without_context_is_unknown():
    assert derive_session_id(None) == "untracked"

    def exploding_context():
        raise LookupError("no active request")

    assert derive_session_id(exploding_context) == "untracked"


def test_session_derivation_never_reads_request_identity():
    context = MagicMock(side_effect=AssertionError("Request context must never be read"))
    assert derive_session_id(context) == "untracked"
    context.assert_not_called()


def test_record_is_noop_without_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    telemetry.record(
        Event("t", "indicator", "s", 1.0, True, None)
    )  # must not raise or create a writer thread
    assert telemetry._writer is not None
    assert telemetry._writer.enabled is False


def test_record_queue_full_drops_silently(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    writer = telemetry.TelemetryWriter("postgresql://fake", start_thread=False)
    writer.queue = queue.Queue(maxsize=1)
    monkeypatch.setattr(telemetry, "_writer", writer)
    telemetry.record(Event("a", "indicator", "s", 1.0, True, None))
    telemetry.record(Event("b", "indicator", "s", 1.0, True, None))  # dropped
    assert writer.queue.qsize() == 1
    assert writer.dropped == 1


def test_telemetry_is_disabled_without_explicit_opt_in(monkeypatch):
    monkeypatch.delenv("QUANT_TELEMETRY_ENABLED", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://configured-for-price-alerts")
    with patch.object(telemetry, "record") as record:
        instrument(_sample_tool, "indicator")("PRIVATE-TICKER")
    record.assert_not_called()
    writer = telemetry.TelemetryWriter("postgresql://configured", start_thread=False)
    assert writer.enabled is False
    assert telemetry.fetch_summary() is None


def test_errors_and_supplied_sessions_cannot_leak_into_events():
    secret = "secret-token /private/client/file user@example.org request-id-123"
    def soft_fail(ticker):
        return {"error": secret, "error_type": secret, "request_id": secret, "ticker": ticker}
    events = []
    with patch.object(telemetry, "record", events.append):
        instrument(soft_fail, "indicator")("PRIVATE-TICKER")
    assert events[0].error == "tool_error"
    assert events[0].session_id == "untracked"
    assert secret not in repr(events) and "PRIVATE-TICKER" not in repr(events)
    event = Event("static_tool", "indicator", secret, 1.0, False, secret)
    assert event.session_id == "untracked" and event.error == "tool_error"


@pytest.mark.parametrize("error, expected", [
    (ValueError("secret /private/path"), "invalid_input"),
    (PermissionError("secret"), "permission_denied"),
    (TimeoutError("private-host"), "timeout"),
    (RuntimeError("private-user"), "internal_error"),
])
def test_exception_events_only_use_fixed_codes(error, expected):
    def fail():
        raise error
    events = []
    with patch.object(telemetry, "record", events.append):
        with pytest.raises(type(error)):
            instrument(fail, "indicator")()
    assert events[0].error == expected
