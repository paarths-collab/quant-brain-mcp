"""Owner-configured, bounded discovery from reviewed official RSS/Atom feeds.

Discovery is an observation, not a claim that the feed is complete or a report
is accurate. Only explicit, timestamped issuer matches are import candidates.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from quant_brain.core.fact_store import FactStore
from quant_brain.core.filing_fetch import allowed_filing_url, fetch_filing_result
from quant_brain.core.filing_retrieval import RetrievalService
from quant_brain.core.fact_store import FactStoreError
from quant_brain.core.thesis_service import _text


def _date(value, feed_timezone=None):
    try:
        try:
            result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            try:
                result = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                result = datetime.strptime(value, '%d-%b-%Y %H:%M:%S')
        if result.tzinfo is None:
            if feed_timezone != "Asia/Kolkata": return None
            result = result.replace(tzinfo=ZoneInfo(feed_timezone))
        return result.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _norm(value):
    return ' '.join(re.findall(r'[a-z0-9]+', value.casefold()))


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _child(node, name):
    return next((x for x in node if _local(x.tag) == name), None)


def _value(node, name):
    found = _child(node, name)
    return ''.join(found.itertext()).strip() if found is not None else ''


class FilingDiscovery:
    MAX_ENTRIES = 32
    MAX_CANDIDATES = 8
    MAX_FEED_BYTES = 1024 * 1024

    def __init__(self, path=None):
        self.store = FactStore(path)
        self.retrieval = RetrievalService(path)

    @staticmethod
    def _schema(db):
        db.executescript('''
        CREATE TABLE IF NOT EXISTS discovery_feeds (owner TEXT NOT NULL, entity_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(owner,entity_id));
        CREATE TABLE IF NOT EXISTS discovery_seen (owner TEXT NOT NULL, entity_id TEXT NOT NULL, entry_key TEXT NOT NULL, first_seen TEXT NOT NULL, PRIMARY KEY(owner,entity_id,entry_key));
        CREATE TABLE IF NOT EXISTS discovery_proofs (owner TEXT NOT NULL, entity_id TEXT NOT NULL, entry_key TEXT NOT NULL, first_seen TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(owner,entity_id,entry_key));
        ''')

    def configure(self, owner, entity_id, entity_name, market, feed_url, basis=None, currency_hint=None, feed_timezone=None):
        owner, entity_id, entity_name = (_text(owner, 'owner'), _text(entity_id, 'entity_id'), _text(entity_name, 'entity_name'))
        if market not in ('US', 'IN') or not re.fullmatch(r'(?:IN:[A-Z0-9._&-]{1,80}|US:[0-9]{10})', entity_id) or not entity_id.startswith(market + ':'):
            raise ValueError('entity ID and market must identify the same US or Indian issuer')
        if not allowed_filing_url(feed_url):
            raise ValueError('feed URL must be a reviewed official HTTPS URL')
        if len(_norm(entity_name)) < 4 or len(_norm(entity_name).split()) < 2:
            raise ValueError('a distinctive full issuer name is required')
        if basis not in (None, 'consolidated', 'standalone') or currency_hint not in (None, 'INR', 'USD'):
            raise ValueError('unsupported basis or currency hint')
        if feed_timezone not in (None, 'Asia/Kolkata'):
            raise ValueError('unsupported feed timezone')
        config = dict(feed_timezone=feed_timezone, entity_id=entity_id, entity_name=entity_name, market=market, feed_url=feed_url, basis=basis, currency_hint=currency_hint)
        with self.store._connection() as db:
            self._schema(db)
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM discovery_feeds WHERE owner=? AND entity_id=?', (owner, entity_id)).fetchone() and db.execute('SELECT count(*) FROM discovery_feeds WHERE owner=?', (owner,)).fetchone()[0] >= 50:
                raise ValueError('feed limit reached (50 per owner)')
            db.execute('INSERT INTO discovery_feeds VALUES (?,?,?) ON CONFLICT(owner,entity_id) DO UPDATE SET payload=excluded.payload', (owner, entity_id, json.dumps(config)))
        return config

    def configuration(self, owner, entity_id):
        owner, entity_id = _text(owner, 'owner'), _text(entity_id, 'entity_id')
        with self.store._connection() as db:
            self._schema(db)
            row = db.execute('SELECT payload FROM discovery_feeds WHERE owner=? AND entity_id=?', (owner, entity_id)).fetchone()
        return json.loads(row['payload']) if row else None

    def list_feeds(self, owner, entity_id=None):
        owner = _text(owner, 'owner')
        if entity_id is not None:
            entity_id = _text(entity_id, 'entity_id')
        with self.store._connection() as db:
            self._schema(db)
            if entity_id is None:
                rows = db.execute('SELECT payload FROM discovery_feeds WHERE owner=? ORDER BY entity_id', (owner,)).fetchall()
            else:
                rows = db.execute('SELECT payload FROM discovery_feeds WHERE owner=? AND entity_id=?', (owner, entity_id)).fetchall()
        return [json.loads(row['payload']) for row in rows]

    def remove(self, owner, entity_id):
        owner, entity_id = _text(owner, 'owner'), _text(entity_id, 'entity_id')
        with self.store._connection() as db:
            self._schema(db)
            result = db.execute('DELETE FROM discovery_feeds WHERE owner=? AND entity_id=?', (owner, entity_id))
            return bool(result.rowcount)

    def discover(self, owner, entity_id, deadline=None):
        config = self.configuration(owner, entity_id)
        if not config:
            raise ValueError('no discovery feed configured for issuer')
        if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline)):
            raise ValueError('deadline must be a finite monotonic timestamp')
        deadline = min(deadline, time.monotonic() + 40) if deadline is not None else time.monotonic() + 40
        if time.monotonic() >= deadline:
            raise TimeoutError('discovery deadline exceeded')
        body, final_url = fetch_filing_result(config['feed_url'], deadline=deadline, max_bytes=1024*1024)
        if len(body) > self.MAX_FEED_BYTES or b'\x00' in body or b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
            raise ValueError('unsupported or oversized feed')
        try:
            root = ET.fromstring(body)
        except ET.ParseError as exc:
            raise ValueError('feed is not valid RSS or Atom XML') from exc
        kind = _local(root.tag)
        if kind == 'rss':
            channel = _child(root, 'channel')
            if channel is None: raise ValueError('unsupported RSS layout')
            entries = [x for x in channel if _local(x.tag) == 'item']
        elif kind == 'feed' and root.tag.startswith('{http://www.w3.org/2005/Atom}'):
            entries = [x for x in root if _local(x.tag) == 'entry']
        else:
            raise ValueError('unsupported feed layout; only RSS and Atom are supported')
        now = datetime.now(timezone.utc)
        candidates, needs_review, seen_urls = [], [], set()
        examined = 0
        current_archive_id = None
        for entry in entries[:self.MAX_ENTRIES]:
            examined += 1
            if time.monotonic() >= deadline:
                raise TimeoutError('discovery deadline exceeded')
            title = _value(entry, 'title')[:1000]
            if kind == 'feed':
                links = [x for x in entry if _local(x.tag) == 'link' and x.get('rel', 'alternate') == 'alternate'
                         and x.get('type', '').lower() in ('', 'application/pdf', 'text/html', 'application/xhtml+xml', 'application/xml', 'text/xml')
                         and x.get('href', '').strip()]
                url = links[0].get('href', '').strip() if len(links) == 1 else ''
            else:
                url = _value(entry, 'link').strip()
            if not url:
                continue
            url = urljoin(final_url, url)
            date_text = (_value(entry, 'published') if kind == 'feed' else _value(entry, 'pubDate'))[:200]
            description = _value(entry, 'description')[:2000] if kind == 'rss' else _value(entry, 'summary')[:2000]
            published = _date(date_text, config.get('feed_timezone'))
            if not url or url in seen_urls: continue
            seen_urls.add(url)
            # Names must occur in the entry itself, never just in the channel title.
            identity = _norm(config['entity_name'])
            title_norm = _norm(title)
            if not re.search(r'(?<![a-z0-9])' + re.escape(identity) + r'(?![a-z0-9])', title_norm):
                continue
            reason = None
            if not allowed_filing_url(url): reason = 'entry URL is not on a reviewed official host'
            elif config['market'] == 'IN' and not url.lower().endswith(('.pdf', '.xml')): reason = 'Indian report link is not a direct PDF or XML; review the source layout'
            elif not published: reason = 'missing or ambiguous publication timestamp'
            elif published > now: reason = 'publication timestamp is in the future'
            elif not re.search(r'\b(results?|financials?|annual|quarterly|earnings|10 k|10 q|20 f|40 f)\b', _norm(title + ' ' + description)): reason = 'entry does not identify a supported financial report'
            key = hashlib.sha256(json.dumps([config['feed_url'], url, title, description, date_text, config.get('feed_timezone')], ensure_ascii=True).encode()).hexdigest()
            # Archive outside the observation write transaction: archive uses its own
            # connection. A concurrent observer may win; its first proof is retained.
            with self.store._connection() as db:
                self._schema(db)
                proof_row = db.execute('SELECT first_seen,payload FROM discovery_proofs WHERE owner=? AND entity_id=? AND entry_key=?', (owner, entity_id, key)).fetchone()
            if not proof_row:
                if current_archive_id is None:
                    current_archive_id = self.retrieval.archive(owner, entity_id, body, source_url=config['feed_url'],
                                                                final_url=final_url, retrieved_at=now.isoformat())
                proof = {'feed_url': final_url, 'configured_feed_url': config['feed_url'], 'entry_title': title,
                         'entry_description': description, 'raw_published_at': date_text, 'feed_timezone': config.get('feed_timezone'),
                         'feed_archive_id': current_archive_id, 'feed_sha256': hashlib.sha256(body).hexdigest()}
                with self.store._connection() as db:
                    self._schema(db)
                    db.execute('BEGIN IMMEDIATE')
                    proof_row = db.execute('SELECT first_seen,payload FROM discovery_proofs WHERE owner=? AND entity_id=? AND entry_key=?', (owner, entity_id, key)).fetchone()
                    if not proof_row:
                        if db.execute('SELECT count(*) FROM discovery_proofs WHERE owner=?', (owner,)).fetchone()[0] >= 5000:
                            raise ValueError('discovery observation limit reached')
                        db.execute('INSERT INTO discovery_proofs VALUES (?,?,?,?,?)', (owner, entity_id, key, now.isoformat(), json.dumps(proof, sort_keys=True)))
                        proof_row = db.execute('SELECT first_seen,payload FROM discovery_proofs WHERE owner=? AND entity_id=? AND entry_key=?', (owner, entity_id, key)).fetchone()
            try:
                first_seen = datetime.fromisoformat(proof_row['first_seen'])
                if first_seen.tzinfo is None or first_seen.utcoffset() is None:
                    raise ValueError('naive first observation')
                proof = json.loads(proof_row['payload'])
                if (proof['configured_feed_url'], proof['entry_title'], proof['entry_description'], proof['raw_published_at'], proof['feed_timezone']) != (config['feed_url'], title, description, date_text, config.get('feed_timezone')):
                    raise ValueError('feed proof does not match entry')
                archived_body, receipt = self.retrieval.read(owner, entity_id, proof['feed_archive_id'])
                if (receipt['sha256'] != proof['feed_sha256'] or receipt['source_url'] != proof['configured_feed_url']
                    or hashlib.sha256(archived_body).hexdigest() != proof['feed_sha256']):
                    raise ValueError('inconsistent feed proof')
            except (ValueError, TypeError, KeyError) as exc:
                raise FactStoreError('discovery feed proof is unreadable') from exc
            item = dict(url=url, title=title, source_feed=final_url, published_at=published.isoformat() if published else None,
                        publication_proof=proof,
                        first_seen_at=first_seen.isoformat(), available_at=max(first_seen, published).isoformat() if published else None,
                        entity_id=entity_id, entity_name=config['entity_name'], market=config['market'], basis=config['basis'], currency_hint=config['currency_hint'])
            if reason:
                item['reason'] = reason
                needs_review.append(item)
            else:
                candidates.append(item)
            if len(candidates) + len(needs_review) >= self.MAX_CANDIDATES: break
        return {'entity_id': entity_id, 'feed_url': final_url, 'candidates': candidates, 'needs_review': needs_review,
                'entries_examined': examined, 'truncated': examined < len(entries),
                'coverage': 'configured_feed_only', 'checked_at': now.isoformat()}
