"""Offline release smoke test. Requires Chrome/Chromium for real PNG export.

Run: python scripts/dev/smoke_test.py
Failures intentionally propagate to a nonzero exit status for CI/deploy checks.
"""
import asyncio
import argparse
import base64
from datetime import timedelta
import json
import os
from urllib.parse import urlsplit

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from starlette.testclient import TestClient

from quant_brain.mcp.server import _image_contents_from_chart_pack, mcp
from quant_brain.tools.intelligence.plotly_dashboard import _to_plotly_json


async def run_live_test(url, token, ticker):
    """Exercise the original authenticated server, not the optional quant_brain.ui.workbench."""
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    calls = [
        ("get_quote", {"tickers": [ticker]}),
        ("get_company_profile", {"ticker": ticker}),
        ("analyze_momentum", {"ticker": ticker, "indicators": ["rsi", "macd"]}),
        ("analyze_trend", {"ticker": ticker, "indicators": ["adx", "aroon"]}),
        ("backtest_sma_crossover", {"ticker": ticker}),
        ("build_trade_plan", {"ticker": ticker, "equity": 100000}),
    ]

    def has_error(value):
        if isinstance(value, dict):
            return bool(value.get("error")) or any(has_error(item) for item in value.values())
        if isinstance(value, list):
            return any(has_error(item) for item in value)
        return False

    async with asyncio.timeout(180):
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token},
                                     timeout=httpx.Timeout(90), follow_redirects=False) as client:
            async with streamable_http_client(url, http_client=client) as (read, write, _):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=90)) as session:
                    await session.initialize()
                    names = {tool.name for tool in (await session.list_tools()).tools}
                    assert all(name in names for name, _ in calls), "Original market tools are missing"
                    print(f"PASS: authenticated MCP initialization and {len(names)} registered tools", flush=True)
                    for name, arguments in calls:
                        result = await session.call_tool(name, arguments)
                        value = result.structuredContent
                        if value is None:
                            value = json.loads(next(item.text for item in result.content if item.type == "text"))
                        if result.isError or has_error(value):
                            raise RuntimeError(f"{name} did not return usable data; inspect that tool's response in your MCP client")
                        print(f"PASS: {name} ({ticker})", flush=True)
    print("PASS: original MCP live workflow; no orders or model calls were made")


async def check_tools():
    tools = await mcp.list_tools()
    names = {tool.name for tool in tools}
    required = {"generate_optimized_verdict", "analyze_momentum", "get_quote",
                "price_alert", "generate_charts"}
    assert required <= names, f"Missing tools: {required - names}"
    assert len(names) == len(tools), "Duplicate tool names"
    print(f"PASS: {len(tools)} MCP tools registered")


def run_test():
    asyncio.run(check_tools())
    with TestClient(mcp.streamable_http_app()) as client:
        response = client.get("/health")
        assert response.status_code == 200, response.text
    print("PASS: HTTP health and application lifespan")
    charts = {
        "timeseries": _to_plotly_json(go.Figure(go.Scatter(
            x=pd.date_range("2026-01-01", periods=3), y=np.array([2., 1., 4.])))),
        "allocation": _to_plotly_json(go.Figure(go.Bar(
            x=np.array(["Asset A", "Asset B"]), y=np.array([0.4, 0.6])))),
    }
    contents = _image_contents_from_chart_pack({"charts": charts})
    images = [item for item in contents if item.type == "image"]
    assert len(images) == len(charts), f"PNG rendering failed: {contents}"
    png = base64.b64decode(images[0].data, validate=True)
    assert png.startswith(b"\x89PNG\r\n\x1a\n"), "Invalid PNG payload"
    print(f"PASS: real MCP chart image export ({len(png)} bytes)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Check a running original MCP server against real market data instead of the offline chart check")
    parser.add_argument("--url", default="http://127.0.0.1:8000/mcp")
    parser.add_argument("--ticker", default="TCS.NS")
    args = parser.parse_args()
    if args.live:
        token = os.environ.get("QUANT_CLIENT_TOKEN", "")
        if len(token) < 32:
            parser.error("Set QUANT_CLIENT_TOKEN from your private local environment before using --live")
        parts = urlsplit(args.url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment
                or (parts.scheme == "http" and parts.hostname not in {"127.0.0.1", "localhost", "::1"})):
            parser.error("Use a loopback HTTP or HTTPS MCP URL without credentials, query, or fragment")
        try:
            asyncio.run(run_live_test(args.url, token, args.ticker))
        except Exception as exc:
            # Do not echo transport exceptions: their text may include private configuration.
            print(f"FAILED: live MCP check ({type(exc).__name__}). Check server availability, bearer configuration and provider access.")
            raise SystemExit(1)
    else:
        run_test()
