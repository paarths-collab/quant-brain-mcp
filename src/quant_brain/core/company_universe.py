"""Bounded owner-scoped catalog of registered issuers and stored facts."""
from __future__ import annotations

from datetime import datetime, timezone
import re

from quant_brain.core.fact_store import FactStore
from quant_brain.core.financial_facts import FinancialFact
from quant_brain.core.thesis_service import _text, _time


class CompanyUniverse:
    MAX_ISSUERS = 500
    MAX_BATCH = 100

    def __init__(self, path=None):
        self.store = FactStore(path)

    @staticmethod
    def _schema(db):
        db.execute('CREATE TABLE IF NOT EXISTS company_universe (owner TEXT NOT NULL, entity_id TEXT NOT NULL, entity_name TEXT NOT NULL, market TEXT NOT NULL, PRIMARY KEY(owner,entity_id))')

    @staticmethod
    def _validate(owner, entity_id, entity_name, market):
        owner, entity_id, entity_name = _text(owner, 'owner'), _text(entity_id, 'entity_id'), _text(entity_name, 'entity_name')
        if market not in ('US', 'IN') or not re.fullmatch(r'(?:IN:[A-Z0-9._&-]{1,80}|US:[0-9]{10})', entity_id) or not entity_id.startswith(market + ':'):
            raise ValueError('entity ID and market must identify the same US or Indian issuer')
        return owner, entity_id, entity_name, market

    def register_in(self, db, owner, entity_id, entity_name, market):
        """Register in the caller's transaction; never commit it here."""
        owner, entity_id, entity_name, market = self._validate(owner, entity_id, entity_name, market)
        self._schema(db)
        old = db.execute('SELECT 1 FROM company_universe WHERE owner=? AND entity_id=?', (owner, entity_id)).fetchone()
        if not old and db.execute('SELECT count(*) FROM company_universe WHERE owner=?', (owner,)).fetchone()[0] >= self.MAX_ISSUERS:
            raise ValueError('issuer catalog limit reached (500 per owner)')
        db.execute('INSERT INTO company_universe VALUES (?,?,?,?) ON CONFLICT(owner,entity_id) DO UPDATE SET entity_name=excluded.entity_name,market=excluded.market', (owner,entity_id,entity_name,market))
        return dict(entity_id=entity_id, entity_name=entity_name, market=market)

    def register(self, owner, entity_id, entity_name, market):
        with self.store._connection() as db:
            self._schema(db)
            db.execute('BEGIN IMMEDIATE')
            return self.register_in(db, owner, entity_id, entity_name, market)

    def register_many(self, owner, companies):
        owner = _text(owner, 'owner')
        if not isinstance(companies, list) or not 1 <= len(companies) <= self.MAX_BATCH:
            raise ValueError('supply 1 to 100 companies')
        parsed = []
        seen = set()
        for company in companies:
            if not isinstance(company, dict) or set(company) != {'entity_id', 'entity_name', 'market'}:
                raise ValueError('each company requires exactly entity_id, entity_name and market')
            _, entity_id, name, market = self._validate(owner, company['entity_id'], company['entity_name'], company['market'])
            if entity_id in seen:
                raise ValueError('duplicate issuer in batch')
            seen.add(entity_id)
            parsed.append((entity_id, name, market))
        with self.store._connection() as db:
            self._schema(db)
            db.execute('BEGIN IMMEDIATE')
            results = [self.register_in(db, owner, *company) for company in parsed]
        return {'issuers': results, 'registered_count': len(results)}

    def search(self, owner, query='', limit=50, offset=0, as_of=None):
        owner = _text(owner, 'owner')
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError('invalid search query')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100 or isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 500:
            raise ValueError('limit must be 1–100 and offset 0–500')
        cutoff = _time(as_of) if as_of is not None else datetime.now(timezone.utc)
        with self.store._connection() as db:
            self._schema(db)
            rows = db.execute('SELECT entity_id,entity_name,market FROM company_universe WHERE owner=? ORDER BY entity_name COLLATE NOCASE,entity_id', (owner,)).fetchall()
            facts = db.execute('SELECT f.* FROM facts f JOIN company_universe u ON f.owner=u.owner AND f.entity_id=u.entity_id WHERE f.owner=?', (owner,)).fetchall()
        eligible = {}
        for row in facts:
            fact = self.store._decode(FinancialFact, row, 'fact')
            if fact.value is not None and fact.available_at is not None and fact.available_at <= cutoff and fact.period_end <= cutoff.date():
                eligible[fact.entity_id] = eligible.get(fact.entity_id, 0) + 1
        items = [dict(row) for row in rows]
        for item in items:
            item['stored_fact_count'] = eligible.get(item['entity_id'], 0)
            item['ready'] = item['stored_fact_count'] > 0
        matching = [item for item in items if query.casefold() in (item['entity_id'] + ' ' + item['entity_name']).casefold()]
        return {'issuers': matching[offset:offset + limit], 'total_matches': len(matching), 'coverage_count': len(items),
                'stored_facts_ready_count': sum(item['ready'] for item in items), 'coverage': 'registered_issuers_only',
                'limit': limit, 'offset': offset, 'next_offset': offset + limit if offset + limit < len(matching) else None}

    def lookup_listed_companies(self, owner, market, query='', limit=50, offset=0, refresh=False):
        """Search an archived official directory; listing is not financial coverage."""
        import csv
        import hashlib
        import io
        import json
        import time
        from quant_brain.core.filing_fetch import fetch_filing_result
        from quant_brain.core.filing_retrieval import RetrievalService
        from quant_brain.core.financial_facts import ProviderUnavailable, ProviderAuthFailed, ProviderRateLimited

        owner = _text(owner, 'owner')
        if market not in ('IN', 'US'):
            raise ValueError('market must be IN or US')
        if not isinstance(query, str) or len(query) > 200:
            raise ValueError('invalid search query')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100 or isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 20000:
            raise ValueError('limit must be 1–100 and offset 0–20000')
        if type(refresh) is not bool:
            raise ValueError('refresh must be a boolean')
        urls = {'IN': 'https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv',
                'US': 'https://www.sec.gov/files/company_tickers.json'}
        url = urls[market]
        directory_entity = 'DIRECTORY:' + market
        archive = RetrievalService(self.store.path)
        with self.store._connection() as db:
            archive._schema(db)
            self._schema(db)
            prior = db.execute('SELECT id FROM filing_originals_v2 WHERE owner=? AND entity_id=? AND source_kind=? AND source_url=? ORDER BY retrieved_at DESC, id DESC LIMIT 1',
                               (owner, directory_entity, 'official_filing', url)).fetchone()
            registered = {r['entity_id'] for r in db.execute('SELECT entity_id FROM company_universe WHERE owner=?', (owner,))}
        cached = archive.read(owner, directory_entity, prior['id']) if prior else None

        def parse(body):
            if not isinstance(body, bytes) or len(body) > 10 * 1024 * 1024 or not body:
                raise ValueError('issuer directory exceeds its size limit or is empty')
            try:
                text = body.decode('utf-8-sig')
                if market == 'IN':
                    reader = csv.DictReader(io.StringIO(text))
                    if not reader.fieldnames:
                        raise ValueError('missing CSV header')
                    reader.fieldnames = [x.strip().upper() for x in reader.fieldnames]
                    if len(set(reader.fieldnames)) != len(reader.fieldnames) or not {'SYMBOL', 'NAME OF COMPANY'} <= set(reader.fieldnames):
                        raise ValueError('unsupported NSE directory layout')
                    raw = iter(reader)
                else:
                    def unique_pairs(pairs):
                        result = {}
                        for key, value in pairs:
                            if key in result: raise ValueError('duplicate directory key')
                            result[key] = value
                        return result
                    data = json.loads(text, object_pairs_hook=unique_pairs)
                    if not isinstance(data, dict):
                        raise ValueError('unsupported SEC directory layout')
                    raw = iter(data.values())
                companies = {}
                truncated = False
                for index, row in enumerate(raw):
                    if index >= 20000:
                        truncated = True
                        break
                    if not isinstance(row, dict): raise ValueError('invalid directory row')
                    if market == 'IN':
                        symbol, name = row.get('SYMBOL'), row.get('NAME OF COMPANY')
                        if not isinstance(symbol, str) or not isinstance(name, str): raise ValueError('invalid NSE row')
                        symbol, name = symbol.strip().upper(), name.strip()
                        if not re.fullmatch(r'[A-Z0-9._&-]{1,80}', symbol) or not 3 <= len(name) <= 200: raise ValueError('invalid NSE issuer metadata')
                        entity, ticker = 'IN:' + symbol, symbol
                    else:
                        cik, ticker, name = row.get('cik_str'), row.get('ticker'), row.get('title')
                        if type(cik) is not int or not 0 <= cik <= 9999999999 or not isinstance(ticker, str) or not isinstance(name, str): raise ValueError('invalid SEC row')
                        ticker, name = ticker.strip().upper(), name.strip()
                        if not re.fullmatch(r'[A-Z0-9.-]{1,30}', ticker) or not 3 <= len(name) <= 200: raise ValueError('invalid SEC issuer metadata')
                        entity = f'US:{cik:010}'
                    if entity in companies:
                        if companies[entity]['entity_name'].casefold() != name.casefold():
                            raise ValueError('conflicting names for one issuer')
                        if ticker not in companies[entity]['tickers']: companies[entity]['tickers'].append(ticker)
                    else:
                        companies[entity] = {'entity_id': entity, 'entity_name': name, 'market': market, 'tickers': [ticker]}
                if not companies:
                    raise ValueError('issuer directory contains no supported entries')
                for company in companies.values(): company['tickers'].sort()
                return sorted(companies.values(), key=lambda x: (x['entity_name'].casefold(), x['entity_id'])), truncated
            except (UnicodeError, csv.Error, json.JSONDecodeError, TypeError) as exc:
                raise ValueError('issuer directory is malformed') from exc

        status, warning = 'cached', None
        if refresh or cached is None:
            try:
                body, final_url = fetch_filing_result(url, deadline=time.monotonic() + 40, max_bytes=10*1024*1024)
                companies, truncated = parse(body)  # Never cache malformed responses.
                archive_id = archive.archive(owner, directory_entity, body, source_url=url, final_url=final_url)
                cached = archive.read(owner, directory_entity, archive_id)
                status = 'live_checked'
            except (ProviderUnavailable, ProviderAuthFailed, ProviderRateLimited, ValueError, TimeoutError, OSError):
                if cached is None:
                    raise
                status = 'cached_only'
                warning = 'Live directory refresh failed; showing the last archived directory, which may be stale.'
        body, receipt = cached
        companies, truncated = parse(body)
        matching = [c for c in companies if query.casefold() in (c['entity_id'] + ' ' + c['entity_name'] + ' ' + ' '.join(c['tickers'])).casefold()]
        items = [{**c, 'registered': c['entity_id'] in registered} for c in matching[offset:offset + limit]]
        age = max(0, (datetime.now(timezone.utc) - datetime.fromisoformat(receipt['retrieved_at'])).total_seconds())
        return {'issuers': items, 'total_matches': len(matching), 'limit': limit, 'offset': offset,
                'next_offset': offset + limit if offset + limit < len(matching) else None,
                'truncated': truncated, 'coverage': 'official_directory_metadata_only', 'status': status,
                'warning': warning, 'source': {'source_url': url, 'final_url': receipt['final_url'],
                'archive_id': receipt['archive_id'], 'sha256': hashlib.sha256(body).hexdigest(),
                'retrieved_at': receipt['retrieved_at'], 'cache_age_seconds': age}}
