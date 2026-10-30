#!/usr/bin/env python3
"""Run a synthetic Thesis Watch journey locally or against an MCP server."""
from __future__ import annotations
import argparse
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.thesis_service import ThesisService


def validate_url(url):
    p = urlsplit(url)
    if p.username is not None or p.password is not None or p.query or p.fragment or not p.hostname:
        raise ValueError('invalid server URL')
    if p.scheme == 'https':
        return
    if p.scheme != 'http':
        raise ValueError('server URL must use HTTPS or loopback HTTP')
    try:
        loopback = ipaddress.ip_address(p.hostname).is_loopback
    except ValueError:
        loopback = p.hostname.lower() == 'localhost'
    if not loopback:
        raise ValueError('server URL must use HTTPS or loopback HTTP')


def local(fixture, db):
    owner = 'synthetic-demo'
    facts = FactService(store=FactStore(db))
    service = ThesisService(db)
    for entry in fixture['facts']:
        facts.record_fact(owner, **entry)
    created = service.create_thesis(owner, fixture['entity_id'], fixture['title'], fixture['hypothesis'], fixture['assumptions'], fixture['baseline_as_of'])
    thesis_id = created['thesis']['id']
    checkpoints = [service.evaluate_thesis(owner, thesis_id, c['observations'], c['as_of'])['checkpoint'] for c in fixture['checkpoints']]
    return {'definition': created, 'checkpoints': checkpoints, 'retrieved': service.get_thesis(owner, thesis_id), 'listed': service.list_theses(owner)}


async def remote(fixture, url, token, *, allow_synthetic_writes=False):
    if not allow_synthetic_writes:
        raise ValueError('Remote synthetic writes require explicit opt-in')
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx.AsyncClient(headers={'Authorization': f'Bearer {token}'}, follow_redirects=False, timeout=30) as client:
        async with streamable_http_client(url, http_client=client) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                available = {t.name for t in (await session.list_tools()).tools}
                required = {'record_fact', 'create_thesis', 'evaluate_thesis', 'get_thesis', 'list_theses'}
                if not required <= available:
                    raise ValueError('required MCP tools unavailable')
                async def call(name, args):
                    result = await session.call_tool(name, args)
                    if result.isError:
                        raise ValueError('MCP tool failed')
                    value = result.structuredContent
                    if value is None:
                        value = json.loads(result.content[0].text)
                    if 'error' in value:
                        raise ValueError('MCP tool failed')
                    return value
                for entry in fixture['facts']:
                    await call('record_fact', entry)
                created = await call('create_thesis', {k:fixture[k] for k in ('entity_id','title','hypothesis','assumptions')} | {'as_of':fixture['baseline_as_of']})
                thesis_id = created['thesis']['id']
                checkpoints = [(await call('evaluate_thesis', {'thesis_id':thesis_id,'observations':c['observations'],'as_of':c['as_of']}))['checkpoint'] for c in fixture['checkpoints']]
                return {'definition':created,'checkpoints':checkpoints,'retrieved':await call('get_thesis', {'thesis_id':thesis_id,'history_limit':10}),'listed':await call('list_theses', {})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', help='persist the local demo in this SQLite database')
    parser.add_argument('--output', help='write full evidence JSON to a new file')
    parser.add_argument('--url', help='MCP streamable HTTP endpoint for an isolated demo owner')
    parser.add_argument('--allow-synthetic-writes', action='store_true', help='Explicitly allow persistent invented records on --url; use only a disposable demo database/owner')
    args = parser.parse_args()
    try:
        if args.db and args.url:
            raise ValueError('--db cannot be used with --url')
        if args.output and Path(args.output).exists():
            raise ValueError('output file already exists')
        fixture = json.loads((ROOT / 'examples/thesis-watch.json').read_text())
        if args.url:
            if not args.allow_synthetic_writes:
                print('Remote demo refused: --url writes invented records. Use an isolated demo owner and add --allow-synthetic-writes, or omit --url for a temporary local database.', file=sys.stderr)
                return 1
            validate_url(args.url)
            token = os.environ.get('QUANT_CLIENT_TOKEN')
            if not token:
                raise ValueError('QUANT_CLIENT_TOKEN is required')
            bundle = asyncio.run(remote(fixture, args.url, token, allow_synthetic_writes=True))
        elif args.db:
            bundle = local(fixture, args.db)
        else:
            with tempfile.TemporaryDirectory() as temp:
                bundle = local(fixture, str(Path(temp) / 'demo.sqlite'))
        print('SYNTHETIC DEMO:ACME - invented facts, not real filings')
        expected = [('holding', [], [], []), ('breached', ['revenue','margin'], [], []), ('holding', [], ['revenue','margin'], []), ('incomplete', [], [], ['revenue','margin'])]
        for spec, checkpoint, want in zip(fixture['checkpoints'], bundle['checkpoints'], expected):
            report = checkpoint['report']; changes = report['changes']
            actual = (report['status'], changes['new_breaches'], changes['recoveries'], changes['became_unknown'])
            if actual != want:
                raise ValueError('demo result did not match expected transitions')
            print(f"{spec['label']}: {report['status']} | new breaches: {changes['new_breaches']} | recoveries: {changes['recoveries']} | became unknown: {changes['became_unknown']}")
        if args.output:
            with open(args.output, 'x', encoding='utf-8') as out:
                json.dump(bundle, out, indent=2); out.write('\n')
        return 0
    except Exception:
        print('Demo failed: check the configuration, server access, or output path.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
