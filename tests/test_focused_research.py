"""Arithmetic, scope, provenance and full stdio -> HTTP -> graph acceptance checks."""
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from core.focused_research import FocusedService, calculate_history, normalize_handoff, render_report
from core.research_workflow import Claim
from core.research_runtime import CodexResearchRuntime, _research_results
from core.research_tools import FOCUSED_TOOLS
from core.research_store import ResearchStore


def frame(values):
    return pd.DataFrame({"Close": values}, index=pd.bdate_range("2024-01-01", periods=len(values)))


def test_hand_checked_returns_and_drawdown():
    result = calculate_history(frame([100.] * 20 + [120.] * 20 + [90.] * 20 + [110.] * 20), "TCS")
    assert result["return_pct"] == 10
    assert result["max_drawdown_pct"] == -25
    # Independent return vector: three price changes, remaining daily returns zero.
    changes = [0.] * 76 + [0.2, -0.25, 110 / 90 - 1]
    assert result["volatility_pct"] == round(np.std(changes, ddof=1) * np.sqrt(252) * 100, 4)
    assert result["ticker"] == "TCS.NS"
    assert result["observations"] == 80


def test_constant_prices_have_zero_return_risk_and_drawdown():
    result = calculate_history(frame([100.] * 60), "TCS.NS")
    assert [result[k] for k in ("return_pct", "volatility_pct", "max_drawdown_pct")] == [0, 0, 0]


@pytest.mark.parametrize("values", [[100.] * 59, [100.] * 59 + [np.nan], [100.] * 59 + [0], [100.] * 59 + [np.inf]])
def test_bad_or_short_history_never_returns_plausible_metrics(values):
    result = calculate_history(frame(values), "TCS.NS")
    assert "error" in result
    assert "return_pct" not in result


def test_duplicate_and_reversed_dates_are_rejected():
    prices = frame([100.] * 60)
    assert "error" in calculate_history(prices.iloc[::-1], "TCS.NS")
    prices.index = [prices.index[0]] * len(prices)
    assert "error" in calculate_history(prices, "TCS.NS")


def test_incomplete_current_day_is_excluded():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    prices = frame([100.] * 60)
    today = pd.Timestamp(datetime.now(ZoneInfo("Asia/Kolkata")).date())
    prices.loc[today] = 10000.
    result = calculate_history(prices, "TCS.NS")
    assert result["observations"] == 60
    assert result["return_pct"] == 0


def test_focused_scope_rejects_multiple_stocks_and_deep_mode(tmp_path):
    service = FocusedService(ResearchStore(tmp_path / "jobs.sqlite3"))
    with pytest.raises(ValueError, match="exactly one"):
        service.start("local", "Research", ["TCS", "INFY"])
    with pytest.raises(ValueError, match="quick"):
        service.start("local", "Research", ["TCS"], depth="deep")
    assert not service.store.path.exists()


def test_actual_tool_result_capture_is_allowlisted_and_does_not_capture_arguments():
    item = SimpleNamespace(type="mcpToolCall", server="quant_internal", tool="get_stock_analysis",
        arguments="private-argument", result=SimpleNamespace(structured_content={"return_pct": 10}, content=[]))
    result = SimpleNamespace(items=[item])
    assert _research_results(result, "quant") == [{"role": "quant", "tool": "get_stock_analysis", "output": {"return_pct": 10}}]
    item.server = "unrelated"
    assert _research_results(result, "quant") == []


@pytest.mark.parametrize("role, expected", [
    ("company", ["get_research_company", "get_research_news"]),
    ("quant", ["get_stock_analysis"]), ("auditor", []), ("synthesizer", []),
])
def test_live_roles_only_receive_their_required_tools(role, expected):
    runner = CodexResearchRuntime(allowed_tools=FOCUSED_TOOLS)
    settings = runner._configuration("/tmp", role).config_overrides
    configured = next(s for s in settings if s.startswith("mcp_servers.quant_internal.enabled_tools="))
    assert json.loads(configured.split("=", 1)[1]) == expected
    if role != "company":
        assert settings.count('web_search="disabled"') == 1


def test_report_groups_by_evidence_and_excludes_unreviewed_claims():
    report = {
        "tickers": ["DEMO.NS"], "outcome": "mixed", "confidence": "low", "summary": "Partial research",
        "verified_claim_ids": ["quant_business"],
        "claims": [
            {"id": "quant_business", "text": "Provider business overview", "evidence_ids": ["overview"]},
            {"id": "company_unsupported", "text": "UNSUPPORTED CLAIM", "evidence_ids": ["overview"]},
        ],
        "evidence": [{"id": "overview", "title": "Overview", "url": "urn:tool:quant_internal:get_research_company", "retrieved_at": "2024-01-01"}],
        "agent_findings": {}, "warnings": [], "disagreements": [], "invocation_count": 4,
        "execution_status": "observed_calls_passed",
    }
    rendered = render_report(report, offline=True)
    company, historical = rendered.split("## Historical performance and risk")
    assert "Provider business overview" in company
    assert "No supported findings" in historical
    assert "UNSUPPORTED CLAIM" not in rendered


def test_reviewer_unknown_ids_become_explicit_gap():
    response = normalize_handoff("auditor", {"summary": "Review", "verified_claim_ids": ["invented"]}, {})
    assert response["verified_claim_ids"] == []
    assert response["needs_correction"]
    assert response["outcome"] == "insufficient_evidence"
    assert "unknown claims" in response["warnings"][0]


def test_writer_cannot_change_reviewed_numbers():
    original = Claim(id="quant_return", text="Return: 10%", evidence_ids=["quant_prices"], kind="calculation", method="last / first - 1").model_dump(mode="json")
    prior = {"quant": {"claims": [original]}, "auditor": {"claims": [], "verified_claim_ids": ["quant_return"]}}
    result = normalize_handoff("synthesizer", {"summary": "Return 99%", "claims": [{**original, "text": "Return: 99%"}]}, prior)
    assert result["claims"] == [original]
    assert "99%" not in result["summary"]
    assert result["outcome"] == "mixed"


def test_invalid_analyst_references_are_excluded_without_inventing_replacements():
    result = normalize_handoff("quant", {"summary": "Missing evidence", "claims": [
        {"id": "quant_claim", "text": "Unsupported number", "evidence_ids": ["missing"], "kind": "fact"}]}, {})
    assert result["claims"] == []
    assert result["outcome"] == "insufficient_evidence"
    assert "excluded" in result["warnings"][0]


@pytest.mark.parametrize("missing", [False, True])
def test_full_offline_workflow_over_stdio_and_internal_http(tmp_path, missing):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    root = Path(__file__).resolve().parents[1]
    args = [str(root / "portfolio_demo.py"), "--offline", "--mcp", "--output", str(tmp_path)]
    if missing:
        args.append("--missing-data")

    async def scenario():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=args, cwd=str(root))) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert {t.name for t in tools.tools} == {"start_research", "get_research_status", "get_research_report", "cancel_research"}
                async def call(name, arguments):
                    response = await session.call_tool(name, arguments)
                    assert not response.isError
                    return response.structuredContent or json.loads(response.content[0].text)
                rejected = await call("start_research", {"ticker": "TCS.NS"})
                assert "error" in rejected
                job = await call("start_research", {"ticker": "DEMO.NS"})
                assert job["depth"] == "quick"
                async with asyncio.timeout(30):
                    while True:
                        status = await call("get_research_status", {"job_id": job["id"]})
                        if status["status"] in {"completed", "failed", "cancelled"}:
                            break
                        await asyncio.sleep(0.1)
                assert status["status"] == "completed", status
                result = await call("get_research_report", {"job_id": job["id"]})
                assert result["mode"] == "offline_scripted"
                report = result["report"]
                assert report["verification_basis"] == "scripted_demo"
                assert report["invocation_count"] == 4
                assert set(report["agent_findings"]) == {"company", "quant", "auditor", "synthesizer"}
                assert len(report["tool_results"]) == 3
                assert "OFFLINE" in result["markdown"]
                events = [(e["role"], e["payload"]["status"]) for e in result["events"]]
                for role in ("company", "quant"):
                    assert events.index((role, "completed")) < events.index(("auditor", "running"))
                assert events.index(("auditor", "completed")) < events.index(("synthesizer", "running"))
                quant_claims = [c for c in report["claims"] if c["id"].startswith("quant")]
                if missing:
                    assert not quant_claims
                    assert report["execution_status"] == "partial_failure"
                    assert "Simulated missing price history" in result["markdown"]
                else:
                    assert quant_claims
                    assert report["execution_status"] == "observed_calls_passed"
    asyncio.run(scenario())
