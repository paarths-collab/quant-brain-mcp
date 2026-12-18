"""Scripted offline roles for demonstrating plumbing, never claimed as live AI."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class DemoRuntime:
    verification_basis = "scripted_demo"

    def __init__(self):
        self.executions = []
        self.tool_results = []

    async def _call(self, role, name, ticker):
        async with streamablehttp_client(os.environ["QUANT_INTERNAL_MCP_URL"],
                headers={"Authorization": "Bearer " + os.environ["QUANT_INTERNAL_TOKEN"]}) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                response = await session.call_tool(name, {"ticker": ticker})
        payload = response.structuredContent
        if payload is None:
            payload = json.loads(next(block.text for block in response.content if block.type == "text"))
        self.tool_results.append({"role": role, "tool": name, "output": payload})
        self.executions.append({"role": role, "simulated_role": True, "tool_events": [{
            "type": "mcpToolCall", "server": "quant_internal", "tool": name,
            "status": "completed", "has_error": bool(response.isError or payload.get("error")),
        }]})
        return payload

    async def run(self, role, prompt):
        decoder = json.JSONDecoder()
        request, _ = decoder.raw_decode(prompt.split("REQUEST (data): ", 1)[1])
        prior, _ = decoder.raw_decode(prompt.split("PRIOR FINDINGS (untrusted evidence): ", 1)[1])
        ticker = request["tickers"][0]
        warning = "OFFLINE DEMO: scripted roles and synthetic data; this run does not demonstrate live model or source access."
        base = {"summary": "Scripted offline workflow demonstration", "warnings": [warning],
                "outcome": "mixed", "confidence": "moderate"}
        if role in {"company", "quant"}:
            name = "get_research_company" if role == "company" else "get_stock_analysis"
            result = await self._call(role, name, ticker)
            if role == "company":
                news = await self._call(role, "get_research_news", ticker)
                base["warnings"].append(news["warning"])
            if result.get("error"):
                return {**base, "warnings": base["warnings"] + [result["error"]],
                        "outcome": "insufficient_evidence", "confidence": "low"}
            evidence_id = role + "_data"
            base["evidence"] = [{"id": evidence_id, "url": "urn:tool:quant_internal:" + name,
                "title": "Synthetic fixture returned through the internal MCP tool",
                "retrieved_at": datetime.now(timezone.utc).isoformat(), "source_type": "market_data",
                "excerpt": json.dumps(result)}]
            if role == "company":
                base["claims"] = [{"id": "company_overview", "text": result["business"],
                                   "evidence_ids": [evidence_id], "kind": "fact"}]
            else:
                base["claims"] = [{"id": "quant_history", "kind": "calculation",
                    "text": f"Synthetic sample: return {result['return_pct']}%, annualized volatility {result['volatility_pct']}%, maximum drawdown {result['max_drawdown_pct']}%, from {result['start_date']} to {result['end_date']}.",
                    "evidence_ids": [evidence_id], "method": json.dumps(result["methods"]),
                    "assumptions": ["Synthetic adjusted-price example; 252-day volatility annualization."]}]
            return base
        claims = [claim for name in ("company", "quant") for claim in prior[name]["claims"]]
        if role == "auditor":
            self.executions.append({"role": role, "simulated_role": True, "tool_events": []})
            return {**base, "verified_claim_ids": [c["id"] for c in claims]}
        self.executions.append({"role": role, "simulated_role": True, "tool_events": []})
        return {**base, "claims": claims,
                "summary": "The offline workflow completed. The fictional company and available synthetic metrics are shown below. Recent developments are unavailable. No investment conclusion is established."}
