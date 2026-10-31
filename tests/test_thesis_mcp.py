"""Thesis Watch through the original MCP dispatch and authenticated HTTP surface."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json

import pytest
from starlette.testclient import TestClient

import quant_brain.mcp.server as server
from quant_brain.core import fact_runtime, thesis_runtime
from quant_brain.core.http_security import SecureMCPMiddleware, authenticated_owner

TOOLS = {"create_thesis", "evaluate_thesis", "get_thesis", "list_theses"}


def fact(fid, year, value, **changes):
    return dict(id=fid, entity_id="DEMO:ACME", metric="revenue", value=value,
                scale="million", kind="monetary", currency="INR", raw_value=value,
                raw_unit="INR million", period_start=f"{year}-01-01", period_end=f"{year}-12-31",
                basis="consolidated", available_at=f"{year+1}-05-01T00:00:00Z",
                source_id=f"synthetic-{year}", source_locator="Synthetic statement, revenue row", **changes)


def snapshot(year):
    return dict(id=f"synthetic-{year}", provider="synthetic_example",
                published_at=f"{year+1}-05-01T00:00:00Z", retrieved_at=f"{year+1}-05-02T00:00:00Z")


def definition():
    return dict(entity_id="DEMO:ACME", title="Synthetic revenue thesis",
                hypothesis="Revenue should exceed the saved annual baseline by at least ten percent.",
                assumptions=[dict(id="growth", label="Revenue change since baseline at least 10%",
                                  baseline_fact_id="base", measure="pct_change", operator="gte", threshold="10")],
                as_of="2023-06-01T00:00:00Z")


def call(name, args, owner="alice"):
    async def run():
        token = authenticated_owner.set(owner)
        try:
            blocks = await server.mcp.call_tool(name, args)
            return json.loads(blocks[0].text)
        finally:
            authenticated_owner.reset(token)
    return asyncio.run(run())


@pytest.fixture
def enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_THESIS_ENABLED", "1")
    monkeypatch.delenv("QUANT_RESEARCH_ENABLED", raising=False)
    monkeypatch.setenv("QUANT_RESEARCH_DB", str(tmp_path / "state.sqlite3"))
    monkeypatch.setattr(fact_runtime, "_service", None)
    monkeypatch.setattr(thesis_runtime, "_service", None)
    return tmp_path


def seed(tool=call):
    for fid, year, value in (("base", 2022, "100"), ("up", 2023, "115"), ("down", 2024, "105")):
        result = tool("record_fact", {"fact": fact(fid, year, value), "snapshot": snapshot(year)})
        assert result.get("recorded"), result


def test_thesis_enabled_and_model_jobs_retired(enabled):
    seed()
    thesis = call("create_thesis", definition())
    assert thesis["thesis"]["id"]
    result = call("start_research", {"question": "example", "tickers": ["AAPL"]})
    assert result["code"] == "legacy_runtime_retired"


def test_default_enabled_ignores_retired_research_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("QUANT_THESIS_ENABLED", raising=False)
    monkeypatch.setenv("QUANT_RESEARCH_ENABLED", "0")
    monkeypatch.setenv("QUANT_RESEARCH_DB", str(tmp_path / "state.sqlite3"))
    monkeypatch.setattr(fact_runtime, "_service", None)
    monkeypatch.setattr(thesis_runtime, "_service", None)
    seed()
    assert call("create_thesis", definition())["thesis"]["id"]


def test_thesis_tools_need_auth_and_honor_explicit_disable(tmp_path, monkeypatch):
    monkeypatch.setenv("QUANT_THESIS_ENABLED", "0")
    monkeypatch.setenv("QUANT_RESEARCH_DB", str(tmp_path / "absent.sqlite3"))
    monkeypatch.setattr(thesis_runtime, "_service", None)
    args = {"create_thesis": definition(), "get_thesis": {"thesis_id": "x"},
            "evaluate_thesis": {"thesis_id": "x", "observations": [], "as_of": "2025-01-01T00:00:00Z"},
            "list_theses": {}}
    for name in TOOLS:
        assert call(name, args[name], owner=None)["code"] == "authentication_required"
        assert "disabled" in call(name, args[name])["error"]
    assert not (tmp_path / "absent.sqlite3").exists()


def test_mcp_checkpoint_transitions_unknown_ownership_and_bounded_history(enabled):
    seed()
    tid = call("create_thesis", definition())["thesis"]["id"]
    def check(fid, as_of):
        return call("evaluate_thesis", dict(thesis_id=tid,
                    observations=[dict(assumption_id="growth", fact_id=fid)], as_of=as_of))
    first = check("up", "2024-06-01T00:00:00Z")
    assert first["checkpoint"]["report"]["status"] == "holding"
    second = check("down", "2025-06-01T00:00:00Z")
    report = second["checkpoint"]["report"]
    assert report["status"] == "breached" and report["changes"]["new_breaches"] == ["growth"]
    assert report["assumptions"][0]["value"] == "5"
    assert check("down", "2025-06-01T00:00:00Z")["duplicate"]
    third = check("unknown-or-foreign", "2025-06-02T00:00:00Z")
    assert third["checkpoint"]["report"]["status"] == "incomplete"
    got = call("get_thesis", {"thesis_id": tid, "history_limit": 1})
    assert got["total_checkpoints"] == 3 and got["history_truncated"] and len(got["checkpoints"]) == 1
    assert call("get_thesis", {"thesis_id": tid}, owner="bob") == call("get_thesis", {"thesis_id": "unknown"}, owner="bob")
    assert call("list_theses", {}, owner="bob") == {"theses": []}


def test_tool_input_bounds_and_safe_storage_failure(enabled, monkeypatch):
    bad = definition()
    bad["assumptions"][0]["threshold"] = "NaN"
    assert call("create_thesis", bad)["code"] == "invalid_input"
    bad["assumptions"] = [dict(definition()["assumptions"][0], id=str(i)) for i in range(25)]
    assert call("create_thesis", bad)["code"] == "invalid_input"
    assert call("get_thesis", {"thesis_id": "x", "history_limit": 11})["code"] == "invalid_input"
    def fail():
        raise OSError("/private/operator/path contains confidential token")
    monkeypatch.setattr(thesis_runtime, "get_thesis_service", fail)
    result = call("list_theses", {})
    assert result["code"] == "storage_unavailable" and "confidential" not in json.dumps(result)


def test_tools_stay_off_private_agent_surface():
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    assert not TOOLS & set(ALLOWED_TOOLS)
    names = {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    assert TOOLS <= names


def test_filing_extraction_feeds_thesis_without_manual_fact_copying(enabled):
    # Invented SEC-format disclosure; exercises the real parser, saved fact IDs,
    # and public tool chain. It is deliberately not a real issuer document.
    accession = "0000000001-25-000001"
    records = [dict(start=f"{year}-01-01", end=f"{year}-12-31", val=value,
                    accn=accession, form="10-K", filed="2025-02-01")
               for year, value in ((2023, 100), (2024, 120))]
    body = json.dumps(dict(cik=1, entityName="Synthetic Example Corp",
                          facts={"us-gaap": {"Revenues": {"units": {"USD": records}}}})).encode()
    document = dict(market="US", entity_id="US:0000000001", entity_name="Synthetic Example Corp",
                    accession=accession, content_base64=base64.b64encode(body).decode())
    comparison = dict(operation="pct_change", inputs=[dict(document=0, metric="revenue", period_end=end)
                      for end in ("2023-12-31", "2024-12-31")])
    extracted = call("analyze_filings", dict(documents=[document], comparisons=[comparison],
                                            as_of="2025-03-01T00:00:00Z"))
    assert "error" not in extracted, extracted
    ids = {item["period_end"]: item["id"] for item in extracted["facts"]}
    args = definition()
    args.update(entity_id="US:0000000001", as_of="2025-03-01T00:00:00Z")
    args["assumptions"][0]["baseline_fact_id"] = ids["2023-12-31"]
    tid = call("create_thesis", args)["thesis"]["id"]
    result = call("evaluate_thesis", dict(thesis_id=tid,
                  observations=[dict(assumption_id="growth", fact_id=ids["2024-12-31"])],
                  as_of="2025-03-02T00:00:00Z"))
    row = result["checkpoint"]["report"]["assumptions"][0]
    assert row["value"] == "20" and row["status"] == "met"
    assert row["evidence"][1]["snapshot"]["content_hash"]
    assert "accession=" in row["evidence"][1]["fact"]["source_locator"]


def test_complete_journey_over_authenticated_original_http(enabled, monkeypatch):
    monkeypatch.setattr(server.mcp, "_session_manager", None)
    tokens = {"alice": "a" * 40, "bob": "b" * 40}
    app = SecureMCPMiddleware(server.mcp.streamable_http_app(), requests_per_minute=200,
                             keys={owner: hashlib.sha256(token.encode()).hexdigest()
                                   for owner, token in tokens.items()})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        counter = 0
        def rpc(method, params, owner="alice"):
            nonlocal counter
            counter += 1
            response = client.post("/mcp", headers={"Authorization": "Bearer " + tokens[owner],
                "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-03-26"},
                json={"jsonrpc": "2.0", "id": counter, "method": method, "params": params})
            assert response.status_code == 200, response.text
            if response.headers.get("content-type", "").startswith("text/event-stream"):
                payload = next(json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: "))
            else:
                payload = response.json()
            assert "error" not in payload, payload
            return payload["result"]
        def tool(name, args, owner="alice"):
            result = rpc("tools/call", {"name": name, "arguments": args}, owner)
            assert not result.get("isError"), result
            return result.get("structuredContent") or json.loads(result["content"][0]["text"])
        assert client.post("/mcp", json={}).status_code == 401
        assert client.post("/mcp", headers={"Authorization": "Bearer " + "x" * 40}, json={}).status_code == 401
        rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                           "clientInfo": {"name": "thesis-test", "version": "1"}})
        assert TOOLS <= {item["name"] for item in rpc("tools/list", {})["tools"]}
        seed(tool)
        tid = tool("create_thesis", definition())["thesis"]["id"]
        report = tool("evaluate_thesis", dict(thesis_id=tid, observations=[dict(assumption_id="growth", fact_id="down")],
                                             as_of="2025-06-01T00:00:00Z"))
        assert report["checkpoint"]["report"]["status"] == "breached"
        assert tool("get_thesis", {"thesis_id": tid})["latest"] == report["checkpoint"]
        assert tool("get_thesis", {"thesis_id": tid}, owner="bob")["code"] == "insufficient_evidence"
        assert tool("list_theses", {}, owner="bob") == {"theses": []}
