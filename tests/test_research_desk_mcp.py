"""Company research through original authenticated MCP dispatch, offline only."""
import asyncio
import hashlib
import json

import pytest
from starlette.testclient import TestClient
import quant_brain.mcp.server as server
from quant_brain.core import fact_runtime, thesis_runtime
from quant_brain.core.http_security import authenticated_owner, SecureMCPMiddleware
from scripts.demos.demo_research_desk import ASOF, ENTITY, scenarios, synthetic_documents

TOOLS = {'get_company_financials','ingest_company_filings','sync_company_filings','watch_company_filings','poll_filing_watches','list_filing_watches','screen_companies','compare_peers','valuation_scenarios','record_guidance','review_guidance'}
TOOLS |= {'configure_filing_sources','get_filing_source_status','get_filing_original'}
TOOLS |= {'configure_filing_feed','list_filing_feeds','discover_company_filings','register_companies',
          'search_companies','screen_universe','preprocess_filing','get_preprocessed_filing',
          'ingest_preprocessed_filing','get_system_status'}
TOOLS.add('lookup_listed_companies')
ARGS = {
 'configure_filing_feed':dict(entity_id=ENTITY,entity_name='Synthetic Corp',market='US',feed_url='https://www.sec.gov/feed.xml'),
 'list_filing_feeds':{},'discover_company_filings':dict(entity_id=ENTITY),
 'register_companies':dict(companies=[]),'search_companies':{},
 'lookup_listed_companies':dict(market='IN'),
 'screen_universe':dict(rules=[],as_of=ASOF),'preprocess_filing':dict(entity_id=ENTITY,content_base64=''),
 'get_preprocessed_filing':dict(processing_id='missing'),
 'ingest_preprocessed_filing':dict(processing_id='missing',document={},as_of=ASOF),'get_system_status':{},
 'configure_filing_sources':dict(entity_id=ENTITY,documents=[]),
 'get_filing_source_status':dict(entity_id=ENTITY),
 'get_filing_original':dict(entity_id=ENTITY,archive_id='missing'),
 'get_company_financials':dict(entity_id=ENTITY,as_of=ASOF),
 'ingest_company_filings':dict(documents=[],as_of=ASOF),
 'sync_company_filings':dict(entity_id=ENTITY,as_of=ASOF),
 'watch_company_filings':dict(entity_id=ENTITY,thesis_id='missing'),
 'poll_filing_watches':dict(as_of=ASOF), 'list_filing_watches':{},
 'screen_companies':dict(entity_ids=[ENTITY],rules=[],as_of=ASOF),
 'compare_peers':dict(entity_ids=[ENTITY],metrics=['revenue'],as_of=ASOF),
 'valuation_scenarios':dict(entity_id=ENTITY,base_fact_id='missing',shares_outstanding='1',net_debt='0',scenarios=scenarios(),as_of=ASOF,cash_flow_basis='fcff'),
 'record_guidance':dict(entity_id=ENTITY,metric='revenue',period_start='2025-04-01',period_end='2025-06-30',lower='80',upper='100',kind='monetary',scale='ones',currency='USD',basis='consolidated',source={},statement='Synthetic',as_of=ASOF),
 'review_guidance':dict(entity_id=ENTITY,as_of=ASOF),
}


def call(name,args,owner='alice'):
    async def dispatch():
        context = authenticated_owner.set(owner)
        try:
            result = await server.mcp.call_tool(name,args)
            return json.loads(result[0].text)
        finally: authenticated_owner.reset(context)
    return asyncio.run(dispatch())


@pytest.fixture
def enabled(tmp_path,monkeypatch):
    monkeypatch.setenv('QUANT_THESIS_ENABLED','1')
    monkeypatch.setenv('QUANT_RESEARCH_DB',str(tmp_path/'state.sqlite3'))
    monkeypatch.setattr(fact_runtime,'_service',None)
    monkeypatch.setattr(thesis_runtime,'_service',None)
    return tmp_path


def test_auth_gate_flag_registry_and_payload_bounds(tmp_path,monkeypatch):
    monkeypatch.setenv('QUANT_THESIS_ENABLED','0')
    monkeypatch.delenv('QUANT_RESEARCH_ENABLED',raising=False)
    monkeypatch.setenv('QUANT_RESEARCH_DB',str(tmp_path/'absent.sqlite3'))
    monkeypatch.setattr(thesis_runtime,'_service',None)
    for name in TOOLS:
        assert call(name,ARGS[name],None)['code']=='authentication_required'
        assert 'disabled' in call(name,ARGS[name])['error']
    assert not (tmp_path/'absent.sqlite3').exists()
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    assert not TOOLS.intersection(ALLOWED_TOOLS)
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert TOOLS <= names
    assert names == set(__import__("json").loads(__import__("importlib.resources", fromlist=["files"]).files("quant_brain.resources").joinpath("tool-catalog.json").read_text())["tools"])


def journey(tool):
    docs=synthetic_documents()
    first=tool('ingest_company_filings',dict(documents=[docs[0]],as_of=ASOF))
    assert first['updated_fact_ids']
    view=tool('get_company_financials',dict(entity_id=ENTITY,as_of=ASOF,currency='USD'))
    base=next(x['fact']['id'] for x in view['rows'] if x['fact']['metric']=='revenue' and x['fact']['period_end']=='2025-03-31')
    ocf=next(x['fact']['id'] for x in view['rows'] if x['fact']['metric']=='operating_cash_flow')
    tid=tool('create_thesis',dict(entity_id=ENTITY,title='Synthetic thesis',hypothesis='Illustrative',assumptions=[dict(id='growth',label='Revenue',baseline_fact_id=base,measure='pct_change',operator='gte',threshold='-10')],as_of=ASOF))['thesis']['id']
    guidance=dict(ARGS['record_guidance'],source={'snapshot':{'id':'test-guidance','provider':'synthetic_example','retrieved_at':'2025-06-01T00:00:00Z','published_at':'2025-06-01T00:00:00Z'},'locator':'invented page'},as_of='2025-06-01T00:00:00Z')
    assert 'guidance' in tool('record_guidance',guidance)
    update=tool('ingest_company_filings',dict(documents=[docs[1]],as_of=ASOF))
    assert update['thesis_updates'][0]['status']=='breached'
    state=tool('get_thesis',dict(thesis_id=tid))
    assert state['latest']['report']['status']=='breached'
    assert state['latest']['report']['assumptions'][0]['evidence'][1]['snapshot']['content_hash']
    assert tool('review_guidance',dict(entity_id=ENTITY,as_of=ASOF))['entries'][0]['status']=='missed'
    rules=[dict(id='margin',metric='net_margin',operator='gte',threshold='10',currency='USD')]
    assert tool('screen_companies',dict(entity_ids=[ENTITY],rules=rules,as_of=ASOF))['companies'][0]['status']=='pass'
    assert tool('compare_peers',dict(entity_ids=[ENTITY],metrics=['net_margin'],as_of=ASOF,currency='USD'))['rows'][0]['metrics'][0]['value']=='20'
    valuation=tool('valuation_scenarios',dict(entity_id=ENTITY,base_fact_id=ocf,shares_outstanding='10',net_debt='0',scenarios=scenarios(),as_of=ASOF,cash_flow_basis='fcff',ocf_proxy=True,market_cap='500'))
    assert len(valuation['scenarios'])==3 and 'implied_growth' in valuation['scenarios'][0]
    watch=tool('watch_company_filings',dict(entity_id=ENTITY,thesis_id=tid))
    assert tool('list_filing_watches',{})['watches'][0]['id']==watch['id']
    return tid


def test_original_dispatch_journey_and_owner_isolation(enabled,monkeypatch):
    tid=journey(call)
    assert call('get_thesis',{'thesis_id':tid},'bob')['code']=='insufficient_evidence'
    assert call('list_filing_watches',{},'bob')['watches']==[]
    assert call('get_company_financials',dict(entity_id=ENTITY,as_of=ASOF),'bob')['rows']==[]
    bad=dict(ARGS['screen_companies'],rules=[{'id':'x','metric':'revenue','operator':'gte','threshold':'0'}]*21)
    assert call('screen_companies',bad)['code']=='invalid_input'
    monkeypatch.setattr('quant_brain.core.filing_monitor._sec_get',lambda _: (_ for _ in ()).throw(RuntimeError('offline')))
    poll=call('poll_filing_watches',dict(as_of=ASOF))
    assert poll['results'][0]['status']=='failed'
    assert call('get_thesis',{'thesis_id':tid})['latest']['report']['status']=='breached'


def test_http_original_protocol_journey(enabled,monkeypatch):
    monkeypatch.setattr(server.mcp,'_session_manager',None)
    token='a'*40
    app=SecureMCPMiddleware(server.mcp.streamable_http_app(),requests_per_minute=200,keys={'alice':hashlib.sha256(token.encode()).hexdigest()})
    with TestClient(app, base_url="http://127.0.0.1") as client:
        count=0
        def rpc(method,params):
            nonlocal count
            count+=1
            response=client.post('/mcp',headers={'Authorization':'Bearer '+token,'Accept':'application/json, text/event-stream','MCP-Protocol-Version':'2025-03-26'},json={'jsonrpc':'2.0','id':count,'method':method,'params':params})
            assert response.status_code==200
            data=next(json.loads(x[6:]) for x in response.text.splitlines() if x.startswith('data: ')) if response.headers.get('content-type','').startswith('text/event-stream') else response.json()
            assert 'error' not in data
            return data['result']
        def tool(name,args):
            result=rpc('tools/call',{'name':name,'arguments':args})
            assert not result.get('isError')
            return result.get('structuredContent') or json.loads(result['content'][0]['text'])
        assert client.post('/mcp',json={}).status_code==401
        rpc('initialize',{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'offline-test','version':'1'}})
        assert TOOLS <= {t['name'] for t in rpc('tools/list',{})['tools']}
        journey(tool)
