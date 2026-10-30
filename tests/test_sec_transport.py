import httpx
import pytest

import quant_brain.core.filing_monitor as monitor
from quant_brain.core.financial_facts import ProviderAuthFailed, ProviderRateLimited, ProviderUnavailable

PATH = "/submissions/CIK0000789019.json"


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.setenv("QUANT_SEC_USER_AGENT", "Public research contact@example.org")
    monkeypatch.setattr(monitor, "_SEC_LAST", 0.0)
    monkeypatch.setattr(monitor, "acquire_sec_slot", lambda deadline: None)
    clock = [100.0]
    monkeypatch.setattr(monitor.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(monitor.time, "sleep", lambda delay: clock.__setitem__(0, clock[0] + delay))
    original = httpx.Client
    calls = []
    def setup(handler):
        def wrapped(request):
            calls.append((str(request.url), clock[0], request.headers["user-agent"]))
            return handler(request, len(calls))
        monkeypatch.setattr(monitor.httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(wrapped), **kwargs))
        return calls, clock
    return setup


def test_transient_retry_uses_fixed_origin_and_throttles(transport):
    calls, _ = transport(lambda req, n: httpx.Response(503) if n == 1 else httpx.Response(200, content=b"{}"))
    assert monitor._sec_get(PATH) == b"{}"
    assert len(calls) == 2 and calls[1][1] - calls[0][1] >= .299999
    assert calls[0][0] == "https://data.sec.gov" + PATH
    assert calls[0][2] == "Public research contact@example.org"


@pytest.mark.parametrize("status", [401, 403])
def test_access_denial_is_never_retried(transport, status):
    calls, _ = transport(lambda req, n: httpx.Response(status))
    with pytest.raises(ProviderAuthFailed):
        monitor._sec_get(PATH)
    assert len(calls) == 1


def test_429_retry_after_is_honored_or_not_retried(transport):
    calls, _ = transport(lambda req, n: httpx.Response(429, headers={"Retry-After": "5"}) if n == 1 else httpx.Response(200, content=b"ok"))
    assert monitor._sec_get(PATH) == b"ok"
    assert calls[1][1] - calls[0][1] >= 5


def test_long_retry_after_is_not_shortened(transport):
    calls, _ = transport(lambda req, n: httpx.Response(429, headers={"Retry-After": "120"}))
    with pytest.raises(ProviderRateLimited):
        monitor._sec_get(PATH)
    assert len(calls) == 1


def test_network_failure_retries_only_once(transport):
    def failing(req, n):
        raise httpx.ConnectError("offline", request=req)
    calls, _ = transport(failing)
    with pytest.raises(ProviderUnavailable):
        monitor._sec_get(PATH)
    assert len(calls) == 2


def test_body_limit_and_redirect_are_not_retried(transport):
    calls, _ = transport(lambda req, n: httpx.Response(200, content=b"a" * (20 * 1024 * 1024 + 1)))
    with pytest.raises(ValueError, match="20 MiB"):
        monitor._sec_get(PATH)
    assert len(calls) == 1
    calls.clear()
    transport(lambda req, n: httpx.Response(302, headers={"Location": "https://example.org"}))
    with pytest.raises(ProviderUnavailable):
        monitor._sec_get(PATH)
    assert len(calls) == 1


def test_lock_wait_consumes_budget(transport, monkeypatch):
    calls, clock = transport(lambda req, n: httpx.Response(200))
    class Lock:
        def acquire(self, timeout):
            clock[0] += 35
            return True
        def release(self):
            pass
    monkeypatch.setattr(monitor, "_SEC_LOCK", Lock())
    with pytest.raises(ProviderUnavailable, match="deadline"):
        monitor._sec_get(PATH)
    assert calls == []


def test_rejects_unsupported_path_and_missing_contact(transport, monkeypatch):
    calls, _ = transport(lambda req, n: httpx.Response(200))
    with pytest.raises(ValueError):
        monitor._sec_get("/submissions/CIK0000789019.json?secret=1")
    monkeypatch.delenv("QUANT_SEC_USER_AGENT")
    with pytest.raises(ValueError):
        monitor._sec_get(PATH)
    assert calls == []


def test_transport_timeout_uses_budget_remaining_after_shared_wait(transport, monkeypatch):
    calls, clock = transport(lambda req, n: httpx.Response(200, content=b'ok'))
    original = httpx.Client
    timeouts = []
    def client(**kwargs):
        timeouts.append(kwargs['timeout'].connect)
        return original(**kwargs)
    monkeypatch.setattr(monitor.httpx, 'Client', client)
    monkeypatch.setattr(monitor, 'acquire_sec_slot', lambda deadline: clock.__setitem__(0, clock[0] + 33))
    assert monitor._sec_get(PATH) == b'ok'
    assert calls and 0 < timeouts[0] <= 2
