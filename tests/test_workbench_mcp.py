"""Exercise the local MCP contract through the real stdio transport."""
import asyncio
import json
import sys
from pathlib import Path

import pandas as pd
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def test_stdio_server_lists_and_calls_tools():
    async def exercise():
        params = StdioServerParameters(command=sys.executable, args=["-m", "quant_brain.mcp.workbench"], cwd=str(ROOT))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert set(tools) == {"demo_backtest", "backtest_csv", "describe_data_sources"}
                assert "csv_text" in tools["backtest_csv"].inputSchema["required"]
                demo = await session.call_tool("demo_backtest", {})
                assert not demo.isError
                data = demo.structuredContent
                assert data["source"]["kind"] == "synthetic_demo"
                assert data["equity"]["total_rows"] >= data["equity"]["returned_rows"]
                json.dumps(data, allow_nan=False)
                sources = (await session.call_tool("describe_data_sources", {})).structuredContent
                assert any(s["status"] == "external reference only; not integrated" for s in sources["sources"])
                bad = (await session.call_tool("backtest_csv", {"csv_text": "bad data"})).structuredContent
                assert bad["error"] == "invalid_input"
    asyncio.run(exercise())


def test_csv_limits_and_valid_input():
    from quant_brain.mcp.workbench import backtest_csv, MAX_CSV_BYTES

    assert backtest_csv("x" * (MAX_CSV_BYTES + 1))["error"] == "invalid_input"
    oversized = "Date,Close,Symbol\n" + "2020-01-01,1,OTHER\n" * 10001
    assert "10,000" in backtest_csv(oversized, symbol="TEST")["message"]
    dates = pd.date_range("2020-01-01", periods=100, freq="D")
    df = pd.DataFrame({"Date": dates.strftime("%Y-%m-%d"), "Open": range(100, 200),
                       "High": range(101, 201), "Low": range(99, 199),
                       "Close": range(100, 200), "Volume": 1000})
    result = backtest_csv(df.to_csv(index=False))
    assert result["source"]["kind"] == "user_supplied_csv"
    assert result["equity"]["total_rows"] == 100
    assert not result["equity"]["truncated"]
    json.dumps(result, allow_nan=False)


def test_csv_symbol_is_reported_without_explicit_filter():
    from quant_brain.mcp.workbench import backtest_csv

    dates = pd.date_range("2020-01-01", periods=100, freq="D")
    frame = pd.DataFrame({"Date": dates.strftime("%Y-%m-%d"), "Symbol": "TCS",
                          "Open": range(100, 200), "High": range(101, 201),
                          "Low": range(99, 199), "Close": range(100, 200), "Volume": 1000})
    assert backtest_csv(frame.to_csv(index=False))["source"]["symbol"] == "TCS"
