"""Real protocol subprocess; no model SDK, API key, HTTP server or model mock."""
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def test_canonical_stdio_owner_and_tools(tmp_path):
    async def run(owner):
        env = {**os.environ, 'QUANT_RESEARCH_DB':str(tmp_path/'research.sqlite3'),
               'QUANT_STDIO_OWNER':owner,'QUANT_THESIS_ENABLED':'1', 'QUANT_RESEARCH_ENABLED':'0',
               'DATABASE_URL':'', 'PYTHONUNBUFFERED':'1'}
        module='quant_brain.mcp.stdio' if owner=='stdio-a' else 'quant_brain.mcp.legacy'
        async with stdio_client(StdioServerParameters(command=sys.executable,args=["-m", module],env=env)) as (read,write):
            async with ClientSession(read,write) as session:
                initialization=await session.initialize()
                assert 'model-independent' in initialization.instructions
                tools = {t.name for t in (await session.list_tools()).tools}
                assert {'configure_filing_sources','get_filing_source_status','get_company_financials'} <= tools
                async def call(name,args):
                    result = await session.call_tool(name,args)
                    assert not result.isError
                    return result.structuredContent or json.loads(result.content[0].text)
                if owner == 'stdio-a':
                    result = await call('configure_filing_sources',dict(entity_id='US:0000000001',documents=[dict(
                        market='US',entity_id='US:0000000001',entity_name='Synthetic Corp',
                        url='https://www.sec.gov/Archives/synthetic.htm',available_at='2025-04-01T00:00:00Z',
                        expected_period_end='2025-03-31')]))
                    assert len(result['documents']) == 1
                status = await call('get_filing_source_status',dict(entity_id='US:0000000001'))
                assert len(status['documents']) == (1 if owner == 'stdio-a' else 0)
                assert (await call('get_company_financials',dict(entity_id='US:0000000001',as_of='2025-12-31T00:00:00Z')))['rows'] == []
    asyncio.run(run('stdio-a'))
    asyncio.run(run('stdio-b'))


def test_config_loader_reads_generated_files_without_executing_shell(tmp_path):
    from unittest.mock import patch
    from quant_brain.mcp.stdio import _load_config
    sentinel=tmp_path/'must-not-exist'
    value=f'$(touch {sentinel})'
    (tmp_path/'research-desk.env').write_text("export QUANT_RESEARCH_DB='"+value+"'\nexport QUANT_THESIS_ENABLED=1\n")
    (tmp_path/'research-sec.env').write_text("export QUANT_SEC_USER_AGENT='Synthetic Research contact@example.org'\n")
    (tmp_path/'research-desk.env').chmod(0o600)
    (tmp_path/'research-sec.env').chmod(0o600)
    with patch.dict(os.environ,{},clear=True):
        _load_config(tmp_path)
        assert os.environ['QUANT_RESEARCH_DB']==value
        assert os.environ['QUANT_SEC_USER_AGENT']=='Synthetic Research contact@example.org'
    assert not sentinel.exists()


def test_config_loader_rejects_shell_commands(tmp_path):
    import pytest
    from quant_brain.mcp.stdio import _load_config
    (tmp_path/'research-desk.env').write_text('export QUANT_THESIS_ENABLED=1; touch forbidden\n')
    with pytest.raises(ValueError): _load_config(tmp_path)
