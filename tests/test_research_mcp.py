"""Authenticated public compatibility and fail-closed retired internal bridge."""
import asyncio

import httpx
import pytest

from quant_brain.core.http_security import authenticated_owner
from quant_brain.core.research_service import ResearchService
from quant_brain.core.research_store import ResearchStore
from tests.research_report_fixtures import historical_report


def test_internal_surface_has_no_executable_tools():
    from quant_brain.mcp.internal import internal_mcp
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    assert asyncio.run(internal_mcp.list_tools()) == []
    assert ALLOWED_TOOLS == ()


def test_internal_http_is_retired_even_with_credentials():
    from quant_brain.mcp.internal import app
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            for headers in ({}, {'Authorization': 'Bearer synthetic-token'}):
                response = await client.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'get_quote', 'arguments': {}}})
                assert response.status_code == 410
                assert response.json() == {'error': 'legacy_runtime_retired'}
    asyncio.run(run())


def test_public_research_compatibility_requires_authenticated_owner():
    import quant_brain.mcp.server as server
    for method, kwargs in [('start', {'question': 'Synthetic', 'tickers': ['EXAMPLE.NS']}), ('status', {'job_id': 'j'}), ('report', {'job_id': 'j'}), ('cancel', {'job_id': 'j'})]:
        assert 'error' in server._research_call(method, **kwargs)


def test_public_controls_return_retirement_without_runtime_or_symbol_resolution(tmp_path, monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import research_service
    service = ResearchService(ResearchStore(tmp_path / 'history.sqlite3'), runtime_factory=lambda: pytest.fail('runtime invoked'))
    monkeypatch.setattr(research_service, 'get_research_service', lambda: service)
    token = authenticated_owner.set('alice')
    try:
        for method, kwargs in [('start', {'question': 'Synthetic', 'tickers': ['AAPL'], 'depth': 'quick'})]:
            assert server._research_call(method, **kwargs)['code'] == 'legacy_runtime_retired'
        assert server._research_call('cancel', job_id='missing') == {'error': 'Research job not found'}
        result = asyncio.run(server.mcp.call_tool('start_research', {'question': 'Synthetic', 'tickers': ['AAPL']}))
        assert 'legacy_runtime_retired' in str(result)
    finally:
        authenticated_owner.reset(token)
    assert not service.store.path.exists()


def test_public_historical_report_is_owner_scoped_and_preserves_provenance(tmp_path, monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import research_service
    service = ResearchService(ResearchStore(tmp_path / 'history.sqlite3'))
    job = service.store.create('alice', 'Synthetic', ['EXAMPLE.NS'], 'quick')
    report = historical_report()
    service.store.update('alice', job['id'], status='completed', report=report)
    monkeypatch.setattr(research_service, 'get_research_service', lambda: service)
    for owner in ('alice', 'bob'):
        token = authenticated_owner.set(owner)
        try:
            result = server._research_call('report', job_id=job['id'])
        finally:
            authenticated_owner.reset(token)
        assert result == ({'id': job['id'], 'status': 'completed', 'report': report, 'events': []} if owner == 'alice' else {'error': 'Research job not found'})
