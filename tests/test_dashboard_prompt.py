"""Protocol-level prompt checks use synthetic inputs and perform no tool calls."""
import json
import asyncio
import hashlib
import os
from pathlib import Path
import sys

import httpx
import pytest
from mcp import ClientSession, McpError, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]


async def check_prompt(session):
    await session.initialize()
    catalog = json.loads((ROOT / "src/quant_brain/resources/tool-catalog.json").read_text())
    assert {tool.name for tool in (await session.list_tools()).tools} == set(catalog["tools"])
    prompts = (await session.list_prompts()).prompts
    assert 'company_dashboard' in {p.name for p in prompts}
    result = await session.get_prompt('company_dashboard', {'company_names':'Synthetic Alpha,Synthetic Beta','period_count':'6'})
    assert len(result.messages) == 1 and result.messages[0].role == 'user'
    text = result.messages[0].content.text
    for expected in ('Synthetic Alpha', 'Synthetic Beta', 'latest 6 individual', 'search_companies', 'get_company_financials',
                     'get_filing_source_status', 'list_theses', 'get_thesis', 'review_guidance', 'UTC', 'INR', 'USD',
                     'three-month quarters', 'not year-to-date', 'get_company_financials and review_guidance may materialize and save', 'read-only mode', 'up to 10 total',
                     'list_theses with limit=100 and filter the returned summaries by issuer',
                     'unknown', 'never assume a currency', 'Do not produce forecasts'):
        assert expected in text
    ids = await session.get_prompt('company_dashboard', {'entity_ids':'US:0000000001,IN:SYNTHETIC'})
    assert 'US:0000000001' in ids.messages[0].content.text
    assert 'latest 8 individual three-month quarters' in ids.messages[0].content.text
    for args in ({}, {'entity_ids':'US:1'}, {'company_names':'Synthetic', 'period_count':'13'},
                 {'company_names':'Synthetic', 'entity_ids':'US:0000000001'},
                 {'company_names':'x' * 601}, {'company_names':'one,two,three,four,five,six'},
                 {'company_names':'line\nbreak'}):
        with pytest.raises(McpError):
            await session.get_prompt('company_dashboard', args)


def test_stdio_prompt_protocol(tmp_path):
    async def run():
        env = {**os.environ, 'QUANT_RESEARCH_DB':str(tmp_path/'research.sqlite3'),
               'QUANT_STDIO_OWNER':'synthetic', 'QUANT_THESIS_ENABLED':'1', 'QUANT_RESEARCH_ENABLED':'0'}
        async with stdio_client(StdioServerParameters(command=sys.executable,args=["-m", "quant_brain.mcp.stdio"],env=env)) as (read,write):
            async with ClientSession(read,write) as session:
                await check_prompt(session)
    asyncio.run(run())


def test_authenticated_http_prompt_protocol(monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core.http_security import SecureMCPMiddleware
    token = 'synthetic-token-for-testing-only-123456789'
    keys = {'synthetic':hashlib.sha256(token.encode()).hexdigest()}
    monkeypatch.setattr(server.mcp, '_session_manager', None)
    app = server.mcp.streamable_http_app()
    secured = SecureMCPMiddleware(app, keys=keys, requests_per_minute=200)

    async def run():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=secured), headers={'Authorization':'Bearer '+token}) as client:
                async with streamable_http_client('http://127.0.0.1/mcp',http_client=client) as (read,write,_):
                    async with ClientSession(read,write) as session:
                        await check_prompt(session)
    asyncio.run(run())
