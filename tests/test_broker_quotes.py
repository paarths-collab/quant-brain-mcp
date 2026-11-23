"""Read-only MCP dispatch using synthetic broker responses."""
import asyncio
import json

import httpx
import pytest

from quant_brain.core.http_security import authenticated_owner
from quant_brain.mcp.server import mcp


def call(broker, owner):
    token = authenticated_owner.set(owner)
    try:
        result = asyncio.run(mcp.call_tool("nse_broker_quote", {"broker": broker, "ticker": "RELIANCE.NS"}))
        return json.loads(result[0].text)
    finally:
        authenticated_owner.reset(token)


@pytest.fixture
def accounts(monkeypatch):
    profile = {"kotak": {"consumer_key": "neo-test", "base_url": "https://e21.kotaksecurities.com"},
               "zerodha": {"api_key": "kite-test", "access_token": "session-test"}}
    monkeypatch.setenv("QUANT_BROKER_ACCOUNTS", json.dumps({"demo": profile}))
    monkeypatch.setenv("QUANT_READ_ONLY", "1")
    return profile


@pytest.mark.parametrize("broker", ["kotak", "zerodha"])
def test_reliance_mcp(monkeypatch, accounts, broker):
    def get(url, *, params, headers, timeout, follow_redirects):
        assert not follow_redirects
        if broker == "kotak":
            assert url == "https://e21.kotaksecurities.com/script-details/1.0/quotes/neosymbol/nse_cm%7C2885/ltp"
            assert headers["Authorization"] == "neo-test"
            payload = [{"exchange": "nse_cm", "exchange_token": "2885", "ltp": "1234.50"}]
        else:
            assert url == "https://api.kite.trade/quote/ltp" and params == {"i": "NSE:RELIANCE"}
            assert headers["Authorization"] == "token kite-test:session-test"
            payload = {"status": "success", "data": {"NSE:RELIANCE": {"last_price": 1234.50}}}
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(httpx, "get", get)
    quote = call(broker, "demo")
    assert (quote["symbol"], quote["currency"], quote["broker"], quote["last_price"]) == (
        "RELIANCE", "INR", broker, 1234.50)
    assert quote["fetched_at"] and quote["market_timestamp"] is None


@pytest.mark.parametrize("owner", [None, "different-user"])
def test_no_shared_account(monkeypatch, accounts, owner):
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: pytest.fail("unexpected broker call"))
    assert call("kotak", owner)["error"] == "broker_not_connected"


@pytest.mark.parametrize(("broker", "status", "data", "error"), [
    ("zerodha", 403, {}, "broker_auth_or_entitlement_denied"),
    ("kotak", 429, {}, "broker_rate_limited"),
    ("kotak", 200, [{"exchange": "bse_cm", "exchange_token": "2885", "ltp": 1}], "quote_unavailable"),
    ("zerodha", 200, {"status": "success", "data": {}}, "quote_unavailable"),
])
def test_provider_errors(monkeypatch, accounts, broker, status, data, error):
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(status, json=data))
    assert call(broker, "demo")["error"] == error
