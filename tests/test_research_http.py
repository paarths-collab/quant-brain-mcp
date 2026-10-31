"""Actual authenticated HTTP research and historical reads without model execution."""
import hashlib
import json

from starlette.testclient import TestClient

from quant_brain.core.http_security import SecureMCPMiddleware
from quant_brain.core.research_service import ResearchService
from quant_brain.core.research_store import ResearchStore
from tests.research_report_fixtures import historical_report


def test_research_over_authenticated_mcp_http(tmp_path, monkeypatch):
    import quant_brain.mcp.server as server
    from quant_brain.core import research_service, fact_runtime
    from tests.test_fact_mcp import fact_dict, snapshot

    db = tmp_path / 'research.sqlite3'
    def forbidden(*a, **kw):
        raise AssertionError('Historical HTTP read attempted embedded execution')
    service = ResearchService(ResearchStore(db), runtime_factory=forbidden, instrument_resolver=forbidden)
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(db))
    monkeypatch.setenv('QUANT_THESIS_ENABLED', '1')
    monkeypatch.setenv('QUANT_RESEARCH_ENABLED', '1')  # obsolete flag must not reactivate execution
    monkeypatch.setattr(research_service, '_service', service)
    monkeypatch.setattr(fact_runtime, '_service', None)
    monkeypatch.setattr(server.mcp, '_session_manager', None)
    tokens = {'alice': 'a' * 40, 'bob': 'b' * 40}
    keys = {owner: hashlib.sha256(token.encode()).hexdigest() for owner, token in tokens.items()}
    app = SecureMCPMiddleware(server.mcp.streamable_http_app(), keys=keys, requests_per_minute=200)
    sequence = 0
    with TestClient(app, base_url='http://127.0.0.1') as client:
        def rpc(method, params, owner='alice'):
            nonlocal sequence
            sequence += 1
            response = client.post('/mcp', headers={
                'Authorization': 'Bearer ' + tokens[owner],
                'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-03-26',
            }, json={'jsonrpc': '2.0', 'id': sequence, 'method': method, 'params': params})
            assert response.status_code == 200, response.text
            payload = (next(json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: '))
                       if response.headers.get('content-type', '').startswith('text/event-stream') else response.json())
            assert 'error' not in payload
            return payload['result']
        def tool(name, arguments, owner='alice'):
            result = rpc('tools/call', {'name': name, 'arguments': arguments}, owner)
            assert not result.get('isError'), result
            return result.get('structuredContent') or json.loads(next(item['text'] for item in result['content'] if item['type'] == 'text'))

        assert client.post('/mcp', json={}).status_code == 401
        assert 'serverInfo' in rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'model-free-http-test', 'version': '1'}})
        assert tool('start_research', {'question': 'Synthetic request', 'tickers': ['EXAMPLE.NS']})['code'] == 'legacy_runtime_retired'
        job = service.store.create('alice', 'Synthetic historical report', ['EXAMPLE.NS'], 'quick')
        report = historical_report()
        service.store.update('alice', job['id'], status='completed', stage='completed', report=report)
        for name in ('get_research_status', 'get_research_report', 'cancel_research'):
            assert tool(name, {'job_id': job['id']}, 'bob') == {'error': 'Research job not found'}
        assert tool('get_research_report', {'job_id': job['id']})['report'] == report
        assert tool('get_research_status', {'job_id': job['id']})['execution_active'] is False
        assert tool('cancel_research', {'job_id': job['id']})['code'] == 'legacy_runtime_retired'
        recorded = tool('record_fact', {'fact': fact_dict('http-fact'), 'snapshot': snapshot()})
        assert recorded['recorded'] is True
        assert tool('get_fact', {'fact_id': 'http-fact'})['fact']['id'] == 'http-fact'
        assert tool('get_fact', {'fact_id': 'http-fact'}, 'bob')['code'] == 'insufficient_evidence'
        monkeypatch.setenv('QUANT_READ_ONLY', '1')
        assert tool('record_fact', {'fact': fact_dict('blocked'), 'snapshot': snapshot()})['code'] == 'read_only_mode'
