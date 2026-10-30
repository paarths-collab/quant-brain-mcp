#!/usr/bin/env python3
"""Exercise company research with invented data, locally or through MCP."""
import argparse
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from scripts.demos.demo_thesis_watch import validate_url
from quant_brain.core.research_demo import load_research_demo
from quant_brain.core.company_financials import CompanyFinancials
from quant_brain.core.research_analytics import ResearchAnalytics
from quant_brain.core.thesis_service import ThesisService
from quant_brain.core.filing_monitor import FilingMonitor

ENTITY = 'US:0000000001'
A1, A2 = '0000000001-25-000001', '0000000001-25-000002'
ASOF = '2026-06-01T00:00:00Z'


def synthetic_documents():
    def row(start, end, val, acc, filed):
        return dict(start=start, end=end, val=val, accn=acc, form='10-Q', filed=filed)
    facts = {'Revenues': [row('2024-01-01','2024-12-31',400,A1,'2025-05-01'), row('2025-01-01','2025-03-31',100,A1,'2025-05-01'), row('2025-04-01','2025-06-30',70,A2,'2025-08-01')],
             'NetIncomeLoss': [row('2024-01-01','2024-12-31',80,A1,'2025-05-01')],
             'NetCashProvidedByUsedInOperatingActivities': [row('2024-01-01','2024-12-31',50,A1,'2025-05-01')]}
    body = json.dumps({'cik':1,'entityName':'Synthetic Example Corp','facts':{'us-gaap':{k:{'units':{'USD':v}} for k,v in facts.items()}}}).encode()
    return [dict(market='US',entity_id=ENTITY,entity_name='Synthetic Example Corp',accession=a,
                 source_url='https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json',
                 content_base64=base64.b64encode(body).decode()) for a in (A1,A2)]


def scenarios():
    return [dict(name=n,growth_rate=g,discount_rate='0.10',terminal_growth='0.02',years=5)
            for n,g in [('Downside','0.02'),('Base','0.05'),('Upside','0.08')]]


def local(db):
    owner = 'local-research'
    demo = load_research_demo(db, owner)
    entities = demo['entity_ids']; as_of = demo['as_of']
    financials = CompanyFinancials(db); analytics = ResearchAnalytics(db)
    views = [financials.get_company_financials(owner, e, as_of, currency='USD') for e in entities]
    rules = [dict(id='margin',metric='net_margin',operator='gte',threshold='10',currency='USD'),
             dict(id='growth',metric='revenue_growth_yoy',operator='gte',threshold='0',currency='USD')]
    screen = analytics.screen_companies(owner, entities, rules, as_of)
    peers = analytics.compare_peers(owner, entities, ['revenue','net_margin','revenue_growth_yoy'], as_of, currency='USD')
    valuation = analytics.valuation_scenarios(owner, entities[0], 'synthetic-0-2025-annual-free_cash_flow', '1000000','0',scenarios(),as_of,market_cap='500000000',cash_flow_basis='fcff')
    thesis = ThesisService(db).get_thesis(owner,demo['thesis_id'])
    guidance = analytics.review_guidance(owner,entities[0],as_of)
    monitor = FilingMonitor(db); docs = synthetic_documents()
    first = monitor.ingest_company_filings(owner,[docs[0]],ASOF)
    base = next(f for f in monitor.store.list_facts(owner,entity_id=ENTITY) if f.metric=='revenue' and f.period_end.isoformat()=='2025-03-31')
    saved = monitor.theses.create_thesis(owner,ENTITY,'Synthetic quarterly thesis','Illustrative resilience',
        [dict(id='growth',label='Revenue change',baseline_fact_id=base.id,measure='pct_change',operator='gte',threshold='-10')],ASOF)
    update = monitor.ingest_company_filings(owner,[docs[1]],ASOF)
    assert any(item.get('thesis_id') == saved['thesis']['id'] and item['status'] == 'breached'
               for item in update['thesis_updates'])
    assert any(v['ttm'] and v['comparisons'] for v in views)
    return dict(financials=views,screen=screen,peers=peers,valuation=valuation,thesis=thesis,guidance=guidance,filing_baseline=first,filing_update=update,filing_thesis=monitor.theses.get_thesis(owner,saved['thesis']['id']))


async def remote(url, token, *, allow_synthetic_writes=False):
    if not allow_synthetic_writes:
        raise ValueError('Remote synthetic writes require explicit opt-in')
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx.AsyncClient(headers={'Authorization':'Bearer '+token},follow_redirects=False,timeout=30) as client:
        async with streamable_http_client(url,http_client=client) as (read,write,_):
            async with ClientSession(read,write) as session:
                await session.initialize()
                async def call(name,args):
                    result = await session.call_tool(name,args)
                    value = result.structuredContent or json.loads(result.content[0].text)
                    if result.isError or 'error' in value: raise ValueError('MCP tool failed')
                    return value
                docs = synthetic_documents()
                first = await call('ingest_company_filings',{'documents':[docs[0]],'as_of':ASOF})
                view = await call('get_company_financials',{'entity_id':ENTITY,'as_of':ASOF,'currency':'USD'})
                base = next(x['fact']['id'] for x in view['rows'] if x['fact']['metric']=='revenue' and x['fact']['period_end']=='2025-03-31')
                ocf = next(x['fact']['id'] for x in view['rows'] if x['fact']['metric']=='operating_cash_flow' and x['fact']['period_end']=='2024-12-31')
                thesis = await call('create_thesis',{'entity_id':ENTITY,'title':'Synthetic quarterly thesis','hypothesis':'Illustrative resilience','assumptions':[dict(id='growth',label='Revenue change',baseline_fact_id=base,measure='pct_change',operator='gte',threshold='-10')],'as_of':ASOF})
                tid = thesis['thesis']['id']
                guidance = await call('record_guidance',dict(entity_id=ENTITY,metric='revenue',period_start='2025-04-01',period_end='2025-06-30',lower='80',upper='100',kind='monetary',scale='ones',currency='USD',basis='consolidated',source={'snapshot':{'id':'synthetic-guidance-demo','provider':'synthetic_example','retrieved_at':'2025-06-01T00:00:00Z','published_at':'2025-06-01T00:00:00Z'},'locator':'Invented guidance'},statement='Invented revenue range',as_of='2025-06-01T00:00:00Z'))
                update = await call('ingest_company_filings',{'documents':[docs[1]],'as_of':ASOF})
                if not any(x['status']=='breached' for x in update['thesis_updates']): raise ValueError('Expected breach missing')
                financials = await call('get_company_financials',{'entity_id':ENTITY,'as_of':ASOF,'currency':'USD'})
                screen = await call('screen_companies',{'entity_ids':[ENTITY],'rules':[dict(id='margin',metric='net_margin',operator='gte',threshold='10',currency='USD')],'as_of':ASOF})
                peers = await call('compare_peers',{'entity_ids':[ENTITY],'metrics':['revenue','net_margin'],'as_of':ASOF,'currency':'USD'})
                valuation = await call('valuation_scenarios',dict(entity_id=ENTITY,base_fact_id=ocf,shares_outstanding='10',net_debt='0',scenarios=scenarios(),as_of=ASOF,cash_flow_basis='fcff',ocf_proxy=True,market_cap='500'))
                review = await call('review_guidance',{'entity_id':ENTITY,'as_of':ASOF})
                # Synthetic issuer IDs must never create jobs that later poll a real provider.
                saved = await call('get_thesis',{'thesis_id':tid})
                return dict(filing_baseline=first,filing_update=update,financials=financials,screen=screen,peers=peers,valuation=valuation,guidance=guidance,guidance_review=review,thesis=saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db'); parser.add_argument('--url'); parser.add_argument('--output')
    parser.add_argument('--allow-synthetic-writes', action='store_true', help='Explicitly allow persistent invented records on --url; use only a disposable demo database/owner')
    args = parser.parse_args()
    try:
        if args.url and args.db: raise ValueError('choose db or url')
        if args.output and Path(args.output).exists(): raise ValueError('output file already exists')
        if args.url:
            if not args.allow_synthetic_writes:
                print('Remote demo refused: --url writes invented records. Use an isolated demo owner and add --allow-synthetic-writes, or omit --url for a temporary local database.', file=sys.stderr)
                return 1
            validate_url(args.url)
            token = os.environ.get('QUANT_CLIENT_TOKEN')
            if not token: raise ValueError('missing token')
            result = asyncio.run(remote(args.url,token,allow_synthetic_writes=True))
        elif args.db: result = local(args.db)
        else:
            with tempfile.TemporaryDirectory() as tmp: result = local(str(Path(tmp)/'research.sqlite3'))
        if args.output:
            with open(args.output,'x',encoding='utf-8') as out: json.dump(result,out,indent=2); out.write('\n')
        print('SYNTHETIC DEMO: invented data and filings; no real issuer or investment opinion.')
        print('Financials, screening, peer comparison, valuation, guidance and filing-driven thesis breach completed.')
        return 0
    except Exception:
        print('Demo failed: check configuration, inputs, server access or output path.',file=sys.stderr)
        return 1

if __name__ == '__main__': sys.exit(main())
