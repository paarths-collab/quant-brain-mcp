#!/usr/bin/env python3
"""Exercise an authenticated disposable MCP deployment without publishing credentials."""
import argparse
import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def payload(result):
    assert not result.isError, 'MCP returned a protocol/tool error'
    return result.structuredContent or json.loads(result.content[0].text)


async def check(url, tokens):
    summary = {'url':url, 'checks':{}, 'warnings':[]}
    with httpx.Client(timeout=90, trust_env=False, follow_redirects=False) as client:
        assert client.get(url+'/health').status_code == 200, 'Health check failed'
        for headers in ({}, {'Authorization':'Bearer invalid-test-token'}):
            assert client.post(url+'/mcp', json={}, headers=headers).status_code == 401, 'Anonymous/invalid authentication not refused'
    summary['checks']['health_and_authentication'] = True
    async with streamablehttp_client(url+'/mcp', headers={'Authorization':'Bearer '+tokens['render-tester']},
            timeout=timedelta(seconds=120), sse_read_timeout=timedelta(seconds=120)) as (read,write,_):
        async with ClientSession(read,write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert len(tools.tools) == 91
            summary['checks']['catalog_91'] = True
            async def call(name, **kwargs):
                return payload(await session.call_tool(name, kwargs))
            run = await call('create_research_run', question='Disposable hosted test: Apple sources plus separately SYNTHETIC arithmetic')
            run_id = run['run_id']
            sources = []
            # Test both issuers independently: one publisher's cloud refusal must
            # not prevent the remaining authentication/calculation/owner checks.
            for query, domain in [('Apple announces results newsroom','apple.com'),
                                  ('Reliance Industries financial reporting','ril.com')]:
                search = await call('search_web',run_id=run_id,query=query,domains=[domain],limit=3)
                result = {'domain':domain, 'search':{k:search.get(k) for k in ('status','provider','coverage','stale','attempts')}}
                fetched = None
                for candidate in search.get('results',[])[:2]:
                    fetched = await call('fetch_web_source',run_id=run_id,url=candidate['url'])
                    if fetched.get('status') == 'retrieved' and fetched.get('text'):
                        break
                result['source'] = {k:fetched.get(k) for k in ('url','status','truncated','published_at','snapshot_id','attempts')} if fetched else {'status':'unavailable'}
                sources.append(result)
            summary['sources'] = sources
            assert any(x['source'].get('status')=='retrieved' for x in sources), 'No original source text retrieved'
            summary['checks']['live_source_retrieval'] = True
            summary['coverage'] = 'partial' if any(x['source'].get('status')!='retrieved' for x in sources) else 'both_test_issuers_retrieved'
            for year,value in [(2023,'100'),(2024,'120')]:
                fid=f'hosted-{run_id}-{year}'
                result=await call('record_fact',fact={
                    'id':fid,'entity_id':'IN:SYNTH','metric':'revenue','metric_definition':'synthetic hosted fixture',
                    'value':value,'raw_value':value,'raw_unit':'INR ones','scale':'ones','kind':'monetary','currency':'INR',
                    'period_start':f'{year}-01-01','period_end':f'{year}-12-31','basis':'consolidated',
                    'available_at':'2025-03-01T00:00:00Z','source_id':'hosted-synthetic-source','source_locator':'synthetic fixture'},
                    snapshot={'id':'hosted-synthetic-source','provider':'synthetic_fixture',
                              'retrieved_at':'2025-03-01T00:00:00Z','published_at':'2025-03-01T00:00:00Z'})
                assert result.get('recorded'), 'Synthetic fact not recorded'
            calc = await call('calculate_metric',operation='pct_change',fact_ids=[f'hosted-{run_id}-2023',f'hosted-{run_id}-2024'],as_of='2025-06-01T00:00:00Z')
            assert calc.get('value') == '20'
            inspected = await call('inspect_calculation',calculation_id=calc['id'])
            assert inspected['calculation']['value'] == '20' and len(inspected['evidence']) == 2
            await call('attach_research_evidence',run_id=run_id,fact_ids=[],calculation_ids=[calc['id']])
            frozen=await call('inspect_research_run',run_id=run_id)
            assert frozen['evidence'] and frozen['calculations']
            summary['checks']['calculations_and_inspectors'] = True
            summary['run_id'] = run_id
            async with streamablehttp_client(url+'/mcp',headers={'Authorization':'Bearer '+tokens['render-other']}) as (br,bw,_):
                async with ClientSession(br,bw) as bob:
                    await bob.initialize()
                    foreign=payload(await bob.call_tool('inspect_research_run',{'run_id':run_id}))
                    missing=payload(await bob.call_tool('inspect_research_run',{'run_id':'missing'}))
                    assert foreign['error']['code'] == missing['error']['code'] == 'insufficient_evidence'
                    foreign_calc=payload(await bob.call_tool('inspect_calculation',{'calculation_id':calc['id']}))
                    assert foreign_calc['error']['code'] == 'insufficient_evidence'
            summary['checks']['owner_isolation'] = True
            summary['warnings'] = ['Financial calculation uses separate synthetic fixtures, not extracted company results.',
                'Disposable instance storage is lost on restart; this is not production persistence.',
                'Search availability and source completeness remain subject to upstream providers.']
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',required=True)
    parser.add_argument('--secrets-file',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    tokens=json.loads(args.secrets_file.read_text())
    summary=asyncio.run(check(args.url.rstrip('/'),tokens))
    args.output.write_text(json.dumps(summary,indent=2)+'\n')
    print('Hosted checks passed: health, bearer refusal, 91 tools, live source, synthetic calculation, inspectors and owner isolation.')


if __name__ == '__main__':
    main()
