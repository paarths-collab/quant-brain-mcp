"""Owner-scoped, immutable thesis definitions and evaluation checkpoints."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.financial_facts import InsufficientEvidence
from quant_brain.core.thesis_engine import Rule, validate_baseline, evaluate_rules


class ThesisStoreError(RuntimeError):
    pass


def _text(value, name, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f'{name} must be a nonempty string of at most {limit} characters')
    return value.strip()


def _time(value):
    if not isinstance(value, str) or len(value) > 40 or 'T' not in value:
        raise ValueError('as_of must be an ISO timezone-aware timestamp')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('as_of must be an ISO timezone-aware timestamp') from exc
    if result.tzinfo is None or result.utcoffset() is None or result > datetime.now(timezone.utc):
        raise ValueError('as_of must be timezone-aware and not in the future')
    return result.astimezone(timezone.utc)


def _hash(payload):
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


class ThesisStore(FactStore):
    MAX_THESES = 100
    MAX_CHECKPOINTS = 100
    @contextmanager
    def _connection(self):
        with super()._connection() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS thesis_definitions (
                owner TEXT NOT NULL, id TEXT NOT NULL, entity_id TEXT NOT NULL,
                payload TEXT NOT NULL, payload_hash TEXT NOT NULL, PRIMARY KEY(owner,id));
            CREATE TABLE IF NOT EXISTS thesis_checkpoints (
                owner TEXT NOT NULL, thesis_id TEXT NOT NULL, id TEXT NOT NULL,
                as_of TEXT NOT NULL, parent_id TEXT, digest TEXT NOT NULL, payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
                PRIMARY KEY(owner,thesis_id,id), UNIQUE(owner,thesis_id,digest),
                UNIQUE(owner,thesis_id,as_of),
                FOREIGN KEY(owner,thesis_id) REFERENCES thesis_definitions(owner,id));
            ''')
            yield db

    @staticmethod
    def definition(row):
        try:
            if _hash(row['payload']) != row['payload_hash']: raise ValueError()
            obj = json.loads(row['payload'])
            if set(obj) != {'id','entity_id','title','hypothesis','assumptions','as_of','created_at'} or obj['id'] != row['id'] or obj['entity_id'] != row['entity_id']:
                raise ValueError()
            _text(obj['id'], 'id'); _text(obj['entity_id'], 'entity_id'); _text(obj['title'], 'title'); _text(obj['hypothesis'], 'hypothesis', 2000)
            rules = [Rule.model_validate(x) for x in obj['assumptions']]
            if not 1 <= len(rules) <= 20 or len({r.id for r in rules}) != len(rules): raise ValueError()
            _time(obj['as_of']); _time(obj['created_at'])
            return obj
        except Exception as exc:
            raise ThesisStoreError('stored thesis data is invalid') from exc

    @staticmethod
    def checkpoint(row):
        try:
            if _hash(row['payload']) != row['payload_hash']: raise ValueError()
            obj = json.loads(row['payload'])
            if set(obj) != {'id','as_of','created_at','parent_id','report'} or obj['id'] != row['id'] or obj['as_of'] != row['as_of'] or obj['parent_id'] != row['parent_id'] or not isinstance(obj['report'], dict): raise ValueError()
            _time(obj['as_of']); _time(obj['created_at'])
            report = obj['report']
            if not isinstance(report.get('assumptions'), list) or not isinstance(report.get('coverage'), dict) or not isinstance(report.get('changes'), dict) or not isinstance(report.get('warnings'), list) or report.get('status') not in ('holding','breached','incomplete'): raise ValueError()
            rows = report['assumptions']
            if not 1 <= len(rows) <= 20 or len({r['id'] for r in rows}) != len(rows): raise ValueError()
            for r in rows:
                if r['status'] not in ('met', 'breached', 'unknown') or not isinstance(r['evidence'], list) or not r['evidence']: raise ValueError()
                for evidence in r['evidence']:
                    if not isinstance(evidence, dict) or set(evidence) != {'fact', 'snapshot'}: raise ValueError()
                    if evidence['fact']['source_id'] != evidence['snapshot']['id']: raise ValueError()
                if r['evidence'][0]['fact']['id'] != r['baseline_fact_id']: raise ValueError()
                if r['status'] != 'unknown' and (len(r['evidence']) != 2 or r['evidence'][1]['fact']['id'] != r['observed_fact_id']): raise ValueError()
            unknown = sum(r['status'] == 'unknown' for r in rows)
            if report['coverage'] != {'total': len(rows), 'evaluated': len(rows)-unknown, 'unknown': unknown}: raise ValueError()
            expected = 'breached' if any(r['status'] == 'breached' for r in rows) else ('incomplete' if unknown else 'holding')
            if report['status'] != expected: raise ValueError()
            return obj
        except Exception as exc:
            raise ThesisStoreError('stored thesis data is invalid') from exc


class ThesisService:
    def __init__(self, path=None):
        self.store = ThesisStore(path)

    def _evidence(self, owner, ids):
        facts, snapshots = {}, {}
        try:
            for fact_id in ids:
                fact = self.store.get_fact(owner, fact_id)
                if fact:
                    facts[fact.id] = fact
                    source = self.store.get_snapshot(owner, fact.source_id)
                    if source: snapshots[source.id] = source
        except FactStoreError as exc:
            raise ThesisStoreError('stored thesis data is invalid') from exc
        return facts, snapshots

    def create_thesis(self, owner, entity_id, title, hypothesis, assumptions, as_of):
        owner = _text(owner, 'owner'); entity_id = _text(entity_id, 'entity_id')
        title = _text(title, 'title'); hypothesis = _text(hypothesis, 'hypothesis', 2000)
        cutoff = _time(as_of)
        if not isinstance(assumptions, list) or not 1 <= len(assumptions) <= 20: raise ValueError('one to twenty assumptions required')
        rules = [Rule.model_validate(x) for x in assumptions]
        facts, snapshots = self._evidence(owner, [r.baseline_fact_id for r in rules])
        validate_baseline(entity_id, rules, facts, snapshots, cutoff)
        obj = {'id': str(uuid.uuid4()), 'entity_id': entity_id, 'title': title, 'hypothesis': hypothesis, 'assumptions': [r.model_dump(mode='json') for r in rules], 'as_of': cutoff.isoformat(), 'created_at': datetime.now(timezone.utc).isoformat()}
        with self.store._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT count(*) FROM thesis_definitions WHERE owner=?', (owner,)).fetchone()[0] >= self.store.MAX_THESES: raise ValueError('thesis limit reached')
            payload = _json(obj)
            db.execute('INSERT INTO thesis_definitions VALUES (?,?,?,?,?)', (owner,obj['id'],entity_id,payload,_hash(payload)))
        return {'thesis': obj, 'checkpoints': [], 'latest': None}

    def get_thesis(self, owner, thesis_id):
        owner = _text(owner, 'owner'); thesis_id = _text(thesis_id, 'thesis_id')
        with self.store._read_connection('thesis_definitions') as db:
            if db is None: raise InsufficientEvidence('thesis not found')
            row = db.execute('SELECT * FROM thesis_definitions WHERE owner=? AND id=?', (owner,thesis_id)).fetchone()
            if not row: raise InsufficientEvidence('thesis not found')
            thesis = self.store.definition(row)
            rows = db.execute('SELECT * FROM thesis_checkpoints WHERE owner=? AND thesis_id=? ORDER BY as_of', (owner,thesis_id)).fetchall()
            if len(rows) > self.store.MAX_CHECKPOINTS: raise ThesisStoreError('stored thesis data is invalid')
            checkpoints = [self.store.checkpoint(r) for r in rows]
            parent = None
            for checkpoint in checkpoints:
                if checkpoint['parent_id'] != parent: raise ThesisStoreError('stored thesis data is invalid')
                parent = checkpoint['id']
        return {'thesis': thesis, 'checkpoints': checkpoints, 'latest': checkpoints[-1] if checkpoints else None}

    def list_theses(self, owner, limit=20):
        owner = _text(owner, 'owner')
        if type(limit) is not int or not 1 <= limit <= 100: raise ValueError('limit must be an integer from 1 to 100')
        with self.store._read_connection('thesis_definitions') as db:
            if db is None: return {'theses': []}
            rows = db.execute('SELECT * FROM thesis_definitions WHERE owner=? ORDER BY rowid DESC LIMIT ?', (owner,limit)).fetchall()
            theses = [self.store.definition(r) for r in rows]
        return {'theses': [{k: t[k] for k in ('id','entity_id','title','as_of','created_at')} for t in theses]}

    def evaluate_thesis(self, owner, thesis_id, observations, as_of):
        owner = _text(owner, 'owner'); thesis_id = _text(thesis_id, 'thesis_id'); cutoff = _time(as_of)
        if not isinstance(observations, list) or len(observations) > 20: raise ValueError('observations must be a list of at most 20 items')
        obs = {}
        for item in observations:
            if not isinstance(item, dict) or set(item) != {'assumption_id','fact_id'}: raise ValueError('invalid observation')
            key = _text(item['assumption_id'], 'assumption_id'); value = _text(item['fact_id'], 'fact_id')
            if key in obs: raise ValueError('duplicate assumption id')
            obs[key] = value
        state = self.get_thesis(owner, thesis_id); thesis = state['thesis']; latest = state['latest']
        rules = [Rule.model_validate(r) for r in thesis['assumptions']]
        if set(obs) - {r.id for r in rules}: raise ValueError('unknown assumption id')
        canonical_time = cutoff.isoformat()
        digest = hashlib.sha256(_json({'thesis_id':thesis_id,'as_of':canonical_time,'observations':obs}).encode()).hexdigest()
        with self.store._connection() as db:
            duplicate = db.execute('SELECT * FROM thesis_checkpoints WHERE owner=? AND thesis_id=? AND digest=?', (owner,thesis_id,digest)).fetchone()
            if duplicate: return {'thesis_id':thesis_id,'checkpoint':self.store.checkpoint(duplicate),'duplicate':True}
        if cutoff < _time(thesis['as_of']) or (latest and cutoff <= _time(latest['as_of'])): raise ValueError('as_of must advance beyond the last checkpoint')
        facts, snapshots = self._evidence(owner, [r.baseline_fact_id for r in rules] + list(obs.values()))
        if latest:
            previous_rows = {}
            for prior in state['checkpoints']:
                for row in prior['report']['assumptions']:
                    if row.get('status') in ('met', 'breached'):
                        previous_rows[row.get('id')] = row
            for row in previous_rows.values():
                candidate = facts.get(obs.get(row.get('id')))
                evidence = row.get('evidence', [])
                if candidate and len(evidence) > 1:
                    previous_fact = evidence[1]['fact']
                    old_end = previous_fact['period_end']
                    new_end = candidate.period_end.isoformat()
                    if new_end < old_end:
                        raise ValueError('observation period cannot move backwards')
                    if new_end == old_end and candidate.id != previous_fact['id']:
                        old_available = datetime.fromisoformat(previous_fact['available_at'].replace('Z', '+00:00'))
                        if candidate.available_at is None or candidate.available_at <= old_available:
                            raise ValueError('different revision for the same period must have a later availability time')
        report = evaluate_rules(thesis['entity_id'], rules, facts, snapshots, obs, cutoff, latest['report'] if latest else None)
        checkpoint = {'id':str(uuid.uuid4()), 'as_of':canonical_time, 'created_at':datetime.now(timezone.utc).isoformat(), 'parent_id':latest['id'] if latest else None, 'report':report}
        payload = _json(checkpoint)
        if len(payload.encode()) > 256*1024: raise ValueError('checkpoint exceeds size limit')
        with self.store._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            duplicate = db.execute('SELECT * FROM thesis_checkpoints WHERE owner=? AND thesis_id=? AND digest=?', (owner,thesis_id,digest)).fetchone()
            if duplicate: return {'thesis_id':thesis_id,'checkpoint':self.store.checkpoint(duplicate),'duplicate':True}
            rows = db.execute('SELECT * FROM thesis_checkpoints WHERE owner=? AND thesis_id=? ORDER BY as_of', (owner,thesis_id)).fetchall()
            if len(rows) >= self.store.MAX_CHECKPOINTS: raise ValueError('checkpoint limit reached')
            current = self.store.checkpoint(rows[-1]) if rows else None
            if (current['id'] if current else None) != checkpoint['parent_id']: raise ValueError('thesis changed concurrently; retry')
            db.execute('INSERT INTO thesis_checkpoints VALUES (?,?,?,?,?,?,?,?)', (owner,thesis_id,checkpoint['id'],canonical_time,checkpoint['parent_id'],digest,payload,_hash(payload)))
        return {'thesis_id':thesis_id,'checkpoint':checkpoint,'duplicate':False}
