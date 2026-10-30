import asyncio

from quant_brain.core.http_security import authenticated_owner


def test_internal_surface_excludes_research_and_mutations():
    from quant_brain.mcp.internal import internal_mcp
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    tools = asyncio.run(internal_mcp.list_tools())
    names = {t.name for t in tools}
    assert all(t.annotations.readOnlyHint is True for t in tools)
    assert all(t.annotations.destructiveHint is False for t in tools)
    assert names == set(ALLOWED_TOOLS)
    assert 'start_research' not in names
    assert 'price_alert' not in names


def test_research_requires_authenticated_owner():
    import quant_brain.mcp.server as server
    assert 'error' in server.start_research('Analyze', ['TCS.NS'])
    assert 'error' in server.get_research_report('not-a-job')


def test_mcp_research_passes_trusted_identity(monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import research_service
    captured = {}
    class Service:
        def start(self, owner, **kwargs):
            captured.update(owner=owner, **kwargs)
            return {'id': 'example', 'status': 'queued'}
    monkeypatch.setattr(research_service, 'get_research_service', lambda: Service())
    async def run():
        token = authenticated_owner.set('test-owner')
        try:
            await server.mcp.call_tool('start_research', {'question': 'Analyze TCS', 'tickers': ['TCS.NS']})
        finally:
            authenticated_owner.reset(token)
    asyncio.run(run())
    assert captured['owner'] == 'test-owner'
    assert captured['tickers'] == ['TCS.NS']


def test_research_not_enabled_by_default(monkeypatch):
    from quant_brain.core.research_service import get_research_service
    import pytest
    monkeypatch.delenv('QUANT_RESEARCH_ENABLED', raising=False)
    with pytest.raises(ValueError, match='disabled'):
        get_research_service()


def _unknown_symbol_service(tmp_path, resolver):
    from quant_brain.core.research_service import ResearchService
    from quant_brain.core.research_store import ResearchStore
    built = []
    return ResearchService(ResearchStore(tmp_path / 'jobs.sqlite3'), lambda: built.append(1), instrument_resolver=resolver), built


def test_mcp_start_research_reports_unsupported_symbol_code(tmp_path, monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import research_service
    from quant_brain.core.instrument_resolver import StaticInstrumentResolver
    service, built = _unknown_symbol_service(tmp_path, StaticInstrumentResolver(['TCS']))
    monkeypatch.setattr(research_service, 'get_research_service', lambda: service)
    token = authenticated_owner.set('test-owner')
    try:
        result = server._research_call('start', question='Analyze Apple', tickers=['AAPL'], depth='quick')
        through_mcp = asyncio.run(server.mcp.call_tool('start_research', {'question': 'Analyze Apple', 'tickers': ['AAPL']}))
    finally:
        authenticated_owner.reset(token)
    assert result['code'] == 'unsupported_symbol'
    assert 'AAPL.NS' in result['error']
    assert set(result) == {'error', 'code'}
    assert 'unsupported_symbol' in str(through_mcp)
    assert built == [] and service._executor is None


def test_mcp_start_research_reports_unavailable_check_code(tmp_path, monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import research_service
    from quant_brain.core.instrument_resolver import UNAVAILABLE, InstrumentCheck
    class Down:
        def check(self, symbol):
            return InstrumentCheck(symbol, UNAVAILABLE)
    service, built = _unknown_symbol_service(tmp_path, Down())
    monkeypatch.setattr(research_service, 'get_research_service', lambda: service)
    token = authenticated_owner.set('test-owner')
    try:
        result = server._research_call('start', question='Analyze TCS', tickers=['TCS'], depth='quick')
    finally:
        authenticated_owner.reset(token)
    assert result['code'] == 'symbol_check_unavailable'
    assert 'no research job was started' in result['error']
    assert built == []


def test_other_validation_errors_have_no_code(monkeypatch):
    import quant_brain.mcp.server as server
    token = authenticated_owner.set('test-owner')
    try:
        result = server._research_call('start', question='x', tickers=[], depth='quick')
    finally:
        authenticated_owner.reset(token)
    assert set(result) == {'error'}
