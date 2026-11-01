"""Security, failure recovery and actual MCP dispatch for the local web workspace."""
import asyncio
import json
from pathlib import Path

import pytest
from quant_brain.core import web_research as web
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence
from quant_brain.core.fact_service import FactService
from quant_brain.core.http_security import authenticated_owner


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_WEB_ENABLED', '1')
    monkeypatch.delenv('QUANT_READ_ONLY', raising=False)
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'local.sqlite'))
    return web.ResearchWorkspace()


def providers_fail(*args):
    raise TimeoutError('synthetic secret must not leak')


def result(url='https://example.com/results'):
    return [{'url': url, 'title': 'Synthetic results', 'content': 'untrusted snippet'}], []


def test_fallback_coverage_and_exact_owner_cache(workspace, monkeypatch):
    run = workspace.create('alice', 'Synthetic research')['run_id']
    monkeypatch.setattr(web, 'searxng', providers_fail)
    monkeypatch.setattr(web, 'wikipedia', lambda q: result('https://en.wikipedia.org/wiki/Synthetic'))
    r = workspace.search('alice', run, 'synthetic')
    assert r['status'] == 'partial' and r['coverage'] == 'wikipedia_only'
    assert r['attempts'][0]['status'] == 'unavailable'
    monkeypatch.setattr(web, 'wikipedia', providers_fail)
    cached = workspace.search('alice', run, 'synthetic')
    assert cached['stale'] and cached['retrieved_at'] == r['retrieved_at']
    assert workspace.search('alice', run, 'different query')['status'] == 'unavailable'
    assert workspace.search('alice', run, 'synthetic', ['example.com'])['status'] == 'unavailable'
    other = workspace.create('bob', 'Synthetic research')['run_id']
    assert workspace.search('bob', other, 'synthetic')['status'] == 'unavailable'
    assert 'secret' not in json.dumps(cached)


def test_primary_degradation_deduplication_and_domain_filter(workspace, monkeypatch):
    run = workspace.create('alice', 'Synthetic research')['run_id']
    monkeypatch.setattr(web, 'searxng', lambda q: ([*result()[0], *result()[0],
        {'url':'https://example.com.evil.test/x'}, {'url':'http://127.0.0.1/x'}], [['engine', 'CAPTCHA']]))
    r = workspace.search('alice', run, 'synthetic', ['example.com'])
    assert len(r['results']) == 1 and r['status'] == 'partial'
    assert r['provider'] == 'searxng' and r['coverage'] == 'web_search'
    assert r['attempts'][0]['engine_failures'] == [{'engine':'engine','reason':'captcha'}]
    assert 'SECRET' not in json.dumps(web.engine_failures([['SECRET/path','SECRET bearer=secret']]))


def test_frozen_source_retry_and_same_url_stale_fallback(workspace, monkeypatch):
    run = workspace.create('alice', 'Synthetic research')['run_id']
    count=[]
    def fetch(url):
        count.append(url)
        if len(count) == 1: raise TimeoutError()
        return b'<p>Synthetic reported revenue 100</p>', 'text/html', url
    monkeypatch.setattr(web, 'read_public', fetch)
    first = workspace.fetch('alice', run, 'https://example.com/report')
    assert len(first['attempts']) == 2 and len(first['snapshot_id']) == 64
    assert first['passages'][0]['locator'] == 'extracted_text:L1'
    monkeypatch.setattr(web, 'read_public', providers_fail)
    cached = workspace.fetch('alice', run, 'https://example.com/report')
    assert cached['status'] == 'cached_only' and cached['stale']
    assert cached['snapshot_id'] == first['snapshot_id']
    assert cached['retrieved_at'] == first['retrieved_at']
    assert workspace.fetch('alice', run, 'https://example.com/other')['text'] is None
    assert len(workspace.inspect('alice', run)['evidence']) == 3


def seed_calculation(workspace):
    snapshot = SourceSnapshot(id='synthetic-source', provider='synthetic_fixture',
        retrieved_at='2025-03-01T00:00:00Z', published_at='2025-03-01T00:00:00Z')
    workspace.add_snapshot('alice', snapshot)
    for year,value in [(2023,'100'),(2024,'120')]:
        workspace.add_fact('alice', FinancialFact(id=f'synthetic-{year}', entity_id='IN:SYNTH',
            metric='revenue',value=value,raw_value=value,raw_unit='INR crore',scale='crore',
            kind='monetary',currency='INR',period_start=f'{year}-01-01',period_end=f'{year}-12-31',
            basis='consolidated',source_id=snapshot.id,source_locator='synthetic fixture',
            available_at='2025-03-01T00:00:00Z'))
    return FactService(workspace).calculate_metric('alice','pct_change',['synthetic-2023','synthetic-2024'])


def test_inspector_preserves_formula_evidence_and_atomic_attachment(workspace):
    run = workspace.create('alice', 'Synthetic calculation')['run_id']
    calc = seed_calculation(workspace)
    inspected = workspace.calculation('alice', calc['id'])
    assert inspected['calculation']['value'] == '20'
    assert inspected['calculation']['inputs'][0]['normalized_value'] == '1000000000'
    assert len(inspected['evidence']) == 2
    assert inspected['formula'] == '(b - a) / abs(a) * 100'
    workspace.attach('alice', run, ['synthetic-2023'], [calc['id']])
    before = workspace.inspect('alice', run)
    with pytest.raises(InsufficientEvidence): workspace.attach('alice', run, ['missing'], [calc['id']])
    assert len(workspace.inspect('alice', run)['activity']) == len(before['activity'])
    with pytest.raises(InsufficientEvidence): workspace.inspect('bob', run)
    with pytest.raises(InsufficientEvidence): workspace.calculation('bob', calc['id'])


def mcp_call(name, args, owner='alice'):
    from quant_brain.mcp.server import mcp
    token=authenticated_owner.set(owner)
    try:
        r=asyncio.run(mcp.call_tool(name,args))
    finally: authenticated_owner.reset(token)
    content=r[0] if isinstance(r,tuple) else r
    return json.loads(next(x.text for x in content if x.type=='text'))


def test_mcp_catalog_readonly_and_cross_owner(workspace, monkeypatch):
    run=mcp_call('create_research_run', {'question':'Synthetic tools'})['run_id']
    assert mcp_call('inspect_research_run',{'run_id':run},'bob')['error']['code']=='insufficient_evidence'
    monkeypatch.setenv('QUANT_READ_ONLY','1')
    for tool,args in [('create_research_run',{'question':'Synthetic'}), ('search_web',{'run_id':run,'query':'x'}),
        ('fetch_web_source',{'run_id':run,'url':'https://example.com'}),
        ('attach_research_evidence',{'run_id':run,'fact_ids':[],'calculation_ids':[]})]:
        assert mcp_call(tool,args)['code']=='read_only_mode'
    assert mcp_call('inspect_research_run',{'run_id':run})['run_id']==run
    from quant_brain.core.tool_policy import annotations_for
    assert annotations_for('search_web').openWorldHint
    assert not annotations_for('inspect_calculation').openWorldHint
    assert annotations_for('inspect_calculation').readOnlyHint


def test_opt_in_limits_and_no_foreign_network(workspace, monkeypatch):
    run=workspace.create('alice','Synthetic')['run_id']
    monkeypatch.setattr(web,'searxng',lambda q: pytest.fail('Network must not run'))
    with pytest.raises(InsufficientEvidence): workspace.search('bob',run,'x')
    monkeypatch.setenv('QUANT_WEB_ENABLED','0')
    with pytest.raises(web.WebDisabled): workspace.search('alice',run,'x')
    monkeypatch.setenv('QUANT_WEB_ENABLED','1')
    with pytest.raises(ValueError): workspace.search('alice',run,'x',limit=100)
    with pytest.raises(ValueError): workspace.search('alice',run,'x',domains=['example.com/path'])
    monkeypatch.setattr(workspace,'MAX_EVENTS',0)
    with pytest.raises(ValueError): workspace.search('alice',run,'x')


def test_searx_config_rejects_credentials_remote_and_redirect_targets(monkeypatch):
    for endpoint in ['https://example.com','http://localhost:8888','http://127.0.0.1:8888/path','http://user:pass@127.0.0.1:8888']:
        monkeypatch.setenv('QUANT_SEARXNG_URL',endpoint)
        with pytest.raises(ValueError): web.searxng('synthetic')


def test_transport_rechecks_redirect_dns_and_exchange_permissions(monkeypatch):
    from quant_brain.core import web_transport as transport
    class Response:
        status=302
        def getheader(self,key,default=None): return 'https://127.0.0.1/private' if key=='Location' else default
    class Connection:
        def __init__(self,*a): pass
        def request(self,*a,**k): pass
        def getresponse(self): return Response()
        def close(self): pass
    seen=[]
    def addresses(host):
        seen.append(host)
        if host=='127.0.0.1': raise ValueError('non-public address')
        return [('synthetic public socket',)]
    monkeypatch.setattr(transport,'public_addresses',addresses)
    monkeypatch.setattr(transport,'_PinnedHTTPS',Connection)
    with pytest.raises(ValueError): transport.read_public('https://example.com')
    assert seen==['example.com']
    monkeypatch.setenv('QUANT_EXCHANGE_FETCH_ENABLED','0')
    with pytest.raises(Exception): transport.read_public('https://www.nseindia.com')
    assert not transport.public_url('https://user:secret@example.com')
    assert not transport.public_url('file:///etc/passwd')


def test_inspection_does_not_initialize_storage(tmp_path):
    w=web.ResearchWorkspace(tmp_path/'absent'/'db')
    with pytest.raises(InsufficientEvidence): w.inspect('alice','missing')
    assert not w.path.parent.exists()


def test_inspector_ui_renders_saved_evidence_and_formula(workspace, monkeypatch):
    pytest.importorskip('streamlit')
    from streamlit.testing.v1 import AppTest
    run=workspace.create('alice','Synthetic inspector UI')['run_id']
    calc=seed_calculation(workspace)
    workspace.attach('alice',run,[],[calc['id']])
    monkeypatch.setattr(web,'read_public',lambda url:(b'<p>Untrusted synthetic evidence</p>','text/html',url))
    workspace.fetch('alice',run,'https://example.com/report')
    monkeypatch.setenv('QUANT_STDIO_OWNER','alice')
    monkeypatch.setenv('QUANT_WORKBENCH_DB',str(workspace.path.parent/'prices.sqlite'))
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'src/quant_brain/ui/workbench.py'),default_timeout=20).run()
    app.radio(key='workspace_view').set_value('Evidence & calculations').run()
    app.text_input(key='inspector_run_id').set_value(run).run()
    assert not app.exception and not app.error
    assert any('(b - a) / abs(a)' in item.value for item in app.code)
    assert any('Untrusted synthetic evidence' in item.value for item in app.text)
    app.text_input(key='inspector_run_id').set_value('missing').run()
    assert any('Run unavailable' in item.value for item in app.error)


def test_policy_failures_never_use_source_cache(workspace, monkeypatch):
    run=workspace.create('alice','Synthetic permissions')['run_id']
    monkeypatch.setattr(web,'read_public',lambda url:(b'Synthetic', 'text/plain',url))
    workspace.fetch('alice',run,'https://example.com/report')
    monkeypatch.setattr(web,'read_public',lambda url:(_ for _ in ()).throw(ValueError('blocked DNS or permission')))
    assert workspace.fetch('alice',run,'https://example.com/report')['status']=='unavailable'


def test_packaged_search_setup_is_private_pinned_and_non_destructive(tmp_path):
    from quant_brain.cli.search_setup import setup
    from importlib.resources import files
    directory=setup(tmp_path/'search')
    assert '127.0.0.1:8888:8080' in (directory/'compose.yml').read_text()
    assert '@sha256:' in (directory/'compose.yml').read_text()
    assert 'json' in (directory/'settings.yml').read_text()
    assert (directory/'.env').stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError): setup(directory)
    assert files('quant_brain.resources').joinpath('search-compose.yml').read_text()==(directory/'compose.yml').read_text()


def test_source_http_refusal_and_transient_status_are_visible(workspace, monkeypatch):
    from quant_brain.core.web_transport import WebSourceError
    run=workspace.create('alice','Synthetic HTTP classification')['run_id']
    def denied(url): raise WebSourceError('source_access_denied',http_status=403)
    monkeypatch.setattr(web,'read_public',denied)
    denied_result=workspace.fetch('alice',run,'https://example.com/report')
    assert denied_result['attempts']==[{'attempt':1,'status':'failed','retryable':False,'code':'source_access_denied','http_status':403}]
    def unavailable(url): raise WebSourceError('source_server_error',retryable=True,http_status=503)
    monkeypatch.setattr(web,'read_public',unavailable)
    failed=workspace.fetch('alice',run,'https://example.com/report')
    assert len(failed['attempts'])==2
    assert all(x['code']=='source_server_error' and x['retryable'] and x['http_status']==503 for x in failed['attempts'])
