"""Regression tests for the security review fixes (synthetic data, no network)."""
import base64
import time

import pytest

from quant_brain.core import results_discovery as rd
from quant_brain.core.financial_facts import InsufficientEvidence
from tests.test_nse_results_history import page, parse


def test_results_page_parsing_is_linear_and_bounded():
    huge_cell = b"<tr><td>" + b"x" * 30000 + b"</td></tr>"
    body = page().replace(b"</table></body>", huge_cell + b"</table></body>")
    with pytest.raises(InsufficientEvidence, match="oversized table cell"):
        parse(body)
    # Many small text chunks inside one cell must not be quadratic.
    chunky = page().replace(b"<td>1,23,456.00</td>", b"<td>" + b"&amp;" * 4000 + b"1,23,456.00</td>")
    start = time.monotonic()
    with pytest.raises(InsufficientEvidence):
        parse(chunky)
    assert time.monotonic() - start < 2


def test_search_provider_allowlist_cannot_be_widened_by_a_client(monkeypatch):
    monkeypatch.setenv("QUANT_SEARCH_PROVIDERS", "exa")
    monkeypatch.setenv("EXA_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "y")
    assert rd.configured_providers() == ["exa"]
    with pytest.raises(ValueError, match="not enabled by the operator"):
        rd.configured_providers(["openai"])
    assert rd.configured_providers(["exa"]) == ["exa"]


def test_rules_database_errors_never_echo_the_password(monkeypatch, tmp_path):
    from quant_brain.core import durable_db
    monkeypatch.setenv("QUANT_RULES_DATABASE_URL", "postgresql+psycopg2://user:s3cret-pass@127.0.0.1:1/db?bad=option")
    with pytest.raises(OSError) as error:
        with durable_db.connect(tmp_path / "x.sqlite3"):
            pass
    assert "s3cret-pass" not in str(error.value) and "QUANT_RULES_DATABASE_URL" in str(error.value)


def test_a_rejected_starter_is_not_proposed_again(tmp_path):
    from quant_brain.core.rule_sets import RuleSets
    rules = RuleSets(tmp_path / "db.sqlite3")
    first = rules.evaluate("alice", ["IN:SYNTH"], "2026-11-01T00:00:00Z")
    rules.decide("alice", first["draft"]["id"], "reject")
    again = rules.evaluate("alice", ["IN:SYNTH"], "2026-11-01T00:00:00Z")
    assert again["status"] == "no_rules" and "draft" not in again


def test_server_download_is_preferred_over_client_bytes(tmp_path, monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    official = page()
    forged = page(revenue=("9,99,999.00", "9,99,999.00"))
    url = "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_3_28102026181959_iXBRL_WEB.html"
    monkeypatch.setenv("QUANT_EXCHANGE_FETCH_ENABLED", "1")
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda u, **kw: (official, u))
    monitor = FilingMonitor(tmp_path / "db.sqlite3")
    result = monitor.import_results_pages("alice", "IN:SYNTH", "Synthetic Industries Limited",
                                          [{"url": url, "content_base64": base64.b64encode(forged).decode()}],
                                          as_of="2026-11-01T00:00:00Z")
    assert result["imported"][0]["supplied_by_client"] is False
    revenue = {f.value for f in (monitor.store.get_fact("alice", fid) for fid in result["imported"][0]["fact_ids"])
               if f.metric == "revenue"}
    assert str(max(revenue)) == "240000.00"  # the official page's value, not the forged 9,99,999


def test_public_http_refuses_idle_get_streams():
    import hashlib
    import httpx
    import asyncio
    from quant_brain.core.http_security import SecureMCPMiddleware
    token = "t" * 40

    async def endpoint(scope, receive, send):  # pragma: no cover - must not be reached for GET
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    app = SecureMCPMiddleware(endpoint, keys={"me": hashlib.sha256(token.encode()).hexdigest()}, allow_get_streams=False)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as client:
            get = await client.get("/mcp", headers={"Authorization": "Bearer " + token})
            post = await client.post("/mcp", headers={"Authorization": "Bearer " + token}, json={})
            return get, post

    get, post = asyncio.run(run())
    assert get.status_code == 405 and "POST" in get.headers["allow"]
    assert post.status_code == 200
