"""Bounded filing discovery, immutable ingestion and leased thesis-update watches.

The built-in discovery adapter uses public SEC submissions/companyfacts. Other
issuers can ingest supported documents; no private or unreviewed web URL is fetched.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from core.company_financials import CompanyFinancials, period_class
from core.fact_store import FactStore, FactStoreError
from core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence, ProviderUnavailable
from core.thesis_service import ThesisService, _time, _text
from core.thesis_engine import Rule, evaluate_rules

_SEC_LOCK = threading.Lock()
_SEC_LAST = 0.0


def _now():
    return datetime.now(timezone.utc).isoformat()


def _body(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _hash(value):
    return hashlib.sha256(_body(value).encode()).hexdigest()


def _sec_get(path):
    """Fixed-origin requests with identification, throttling and bounded bodies."""
    global _SEC_LAST
    contact = os.getenv("QUANT_SEC_USER_AGENT", "")
    if not 10 <= len(contact) <= 250 or any(c in contact for c in "\r\n"):
        raise ValueError("Set QUANT_SEC_USER_AGENT to an application name and public contact before SEC sync")
    if not re.fullmatch(r"/(?:submissions/CIK[0-9]{10}|api/xbrl/companyfacts/CIK[0-9]{10})\.json", path):
        raise ValueError("unsupported SEC endpoint")
    deadline = time.monotonic() + 35
    if not _SEC_LOCK.acquire(timeout=35):
        raise ProviderUnavailable('SEC request deadline exceeded')
    try:
        delay = max(0, .3 - (time.monotonic() - _SEC_LAST))
        if delay:
            time.sleep(delay)
        _SEC_LAST = time.monotonic()
        try:
            with httpx.Client(timeout=httpx.Timeout(5.0), follow_redirects=False, trust_env=False) as client:
                with client.stream("GET", "https://data.sec.gov" + path,
                                   headers={"User-Agent": contact, "Accept-Encoding": "identity"}) as response:
                    if response.status_code != 200:
                        raise ProviderUnavailable("SEC source unavailable or rate limited; retry later")
                    chunks, total = [], 0
                    for chunk in response.iter_bytes():
                        if time.monotonic() >= deadline: raise ProviderUnavailable('SEC request deadline exceeded')
                        total += len(chunk)
                        if total > 20 * 1024 * 1024:
                            raise ValueError("SEC response exceeds 20 MiB")
                        chunks.append(chunk)
                    return b"".join(chunks)
        except (ValueError, ProviderUnavailable):
            raise
        except Exception as exc:
            raise ProviderUnavailable("SEC retrieval failed; stored evidence was not replaced") from exc
    finally:
        _SEC_LOCK.release()


class FilingMonitor:
    def __init__(self, path=None):
        self.store = FactStore(path)
        self.financials = CompanyFinancials(path)
        self.theses = ThesisService(path)

    def _schema(self, db):
        db.executescript("""
            CREATE TABLE IF NOT EXISTS desk_imports (
                owner TEXT NOT NULL, id TEXT NOT NULL, entity_id TEXT NOT NULL,
                payload TEXT NOT NULL, checksum TEXT NOT NULL, PRIMARY KEY(owner,id));
            CREATE TABLE IF NOT EXISTS desk_watches (
                owner TEXT NOT NULL, id TEXT NOT NULL, entity_id TEXT NOT NULL,
                thesis_id TEXT NOT NULL, interval_minutes INTEGER NOT NULL,
                next_check TEXT NOT NULL, lease_until TEXT, last_result TEXT,
                PRIMARY KEY(owner,id), UNIQUE(owner,entity_id,thesis_id));
        """)

    def _import(self, owner, document, as_of):
        from core.filing_service import Document, load_document
        cutoff = _time(as_of)
        parsed = load_document(Document.model_validate(document))
        snapshot = parsed.snapshot
        if snapshot.published_at and snapshot.published_at > cutoff:
            raise InsufficientEvidence("disclosure was not available by the cutoff")
        facts = [f for f in parsed.facts if f.available_at is not None and f.available_at <= cutoff
                 and f.period_end <= cutoff.date()]
        if not facts:
            raise InsufficientEvidence("no source facts available by cutoff")
        # An unchanged accession remains one import even if the containing live
        # companyfacts JSON changes when unrelated new filings are published.
        signature = sorted((_body({k: f.model_dump(mode="json")[k] for k in (
            "entity_id", "metric", "metric_definition", "value", "scale", "kind", "currency",
            "period_start", "period_end", "basis", "available_at")})) for f in facts)
        key = _hash([parsed.entity_id, snapshot.document_id or snapshot.content_hash, signature])
        result = {"id": key, "entity_id": parsed.entity_id, "snapshot": snapshot.model_dump(mode="json"),
                  "parser": parsed.parser, "fact_ids": [f.id for f in facts], "created_at": _now(),
                  "warnings": list(parsed.warnings)}
        with self.store._connection() as db:
            self._schema(db)
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM desk_imports WHERE owner=? AND id=?", (owner, key)).fetchone()
            if old:
                saved = json.loads(old["payload"])
                if _hash(saved) != old["checksum"]:
                    raise FactStoreError("invalid saved filing import")
                return {**saved, "duplicate": True}
            if db.execute("SELECT count(*) FROM desk_imports WHERE owner=?", (owner,)).fetchone()[0] >= 500:
                raise ValueError("filing import limit reached (500 per owner)")
            old_snapshot = db.execute("SELECT * FROM fact_snapshots WHERE owner=? AND id=?", (owner, snapshot.id)).fetchone()
            if old_snapshot:
                previous = self.store._decode(SourceSnapshot, old_snapshot, "snapshot")
                if previous.model_dump(exclude={"retrieved_at"}) != snapshot.model_dump(exclude={"retrieved_at"}):
                    raise ValueError("source metadata conflict")
                snapshot = previous
                result["snapshot"] = snapshot.model_dump(mode="json")
            self.store._put_in(db, "snapshot", self.store.MAX_SNAPSHOTS, owner, snapshot, None)
            for fact in facts:
                self.store._put_in(db, "fact", self.store.MAX_FACTS, owner, fact, None, self.store._fact_extra(fact))
            db.execute("INSERT INTO desk_imports VALUES (?,?,?,?,?)",
                       (owner, key, parsed.entity_id, _body(result), _hash(result)))
        return {**result, "duplicate": False}

    def _update_theses(self, owner, entity_id, as_of):
        updates = []
        for summary in self.theses.list_theses(owner, limit=100)["theses"]:
            if summary["entity_id"] != entity_id:
                continue
            state = self.theses.get_thesis(owner, summary["id"])
            if _time(as_of) < _time(state["thesis"]["as_of"]):
                continue
            observations = []
            for rule in state["thesis"]["assumptions"]:
                base = self.store.get_fact(owner, rule["baseline_fact_id"])
                if base is None:
                    continue
                try:
                    view = self.financials.select(owner, entity_id, base.metric, as_of,
                                                  period=period_class(base), basis=base.basis, currency=base.currency)
                    if view["fact"]["period_end"] > base.period_end.isoformat():
                        observations.append({"assumption_id": rule["id"], "fact_id": view["fact"]["id"]})
                except (ValueError, InsufficientEvidence):
                    continue
            latest = state["latest"]
            previous = {r["id"]: r["observed_fact_id"] for r in latest["report"]["assumptions"] if r["observed_fact_id"]} if latest else {}
            current = {r["assumption_id"]: r["fact_id"] for r in observations}
            if latest and previous == current:
                rules = [Rule.model_validate(r) for r in state["thesis"]["assumptions"]]
                facts, snapshots = self.theses._evidence(owner, [r.baseline_fact_id for r in rules] + list(current.values()))
                try:
                    preview = evaluate_rules(entity_id, rules, facts, snapshots, current, _time(as_of), latest["report"])
                    before = [(r["id"], r["status"], r.get("reason"), r.get("value")) for r in latest["report"]["assumptions"]]
                    after = [(r["id"], r["status"], r.get("reason"), r.get("value")) for r in preview["assumptions"]]
                    if before == after:
                        updates.append({"thesis_id": summary["id"], "status": "unchanged"})
                        continue
                except (ValueError, InsufficientEvidence):
                    updates.append({"thesis_id": summary["id"], "status": "needs_review", "reason": "Evidence or checkpoint ordering requires review; history was preserved"})
                    continue
            if not latest and not current:
                updates.append({"thesis_id": summary["id"], "status": "unchanged"})
                continue
            try:
                evaluated = self.theses.evaluate_thesis(owner, summary["id"], observations, as_of)
                report = evaluated["checkpoint"]["report"]
                updates.append({"thesis_id": summary["id"], "status": report["status"],
                                "checkpoint_id": evaluated["checkpoint"]["id"], "changes": report["changes"],
                                "coverage": report["coverage"]})
            except (ValueError, InsufficientEvidence):
                updates.append({"thesis_id": summary["id"], "status": "needs_review",
                                "reason": "Evidence or checkpoint ordering requires review; history was preserved"})
        return updates

    def ingest_company_filings(self, owner, documents, as_of):
        owner = _text(owner, "owner")
        _time(as_of)
        if not isinstance(documents, list) or not 1 <= len(documents) <= 3:
            raise ValueError("supply one to three supported filing documents")
        imports, failures = [], []
        for index, document in enumerate(documents):
            try:
                imports.append(self._import(owner, document, as_of))
            except (ValueError, InsufficientEvidence) as exc:
                failures.append({"index": index, "reason": str(exc)[:500]})
        if not imports:
            raise InsufficientEvidence("no supported facts extracted from supplied filings", {"failures": failures})
        updates = [update for entity in sorted({i["entity_id"] for i in imports})
                   for update in self._update_theses(owner, entity, as_of)]
        return {"imports": imports, "failures": failures, "updated_fact_ids": [fid for item in imports if not item["duplicate"] for fid in item["fact_ids"]],
                "thesis_updates": updates, "warnings": ["Extraction remains unverified; inspect source locations and coverage."]}

    def sync_company_filings(self, owner, entity_id, as_of, max_filings=8):
        owner = _text(owner, "owner")
        cutoff = _time(as_of)
        if not re.fullmatch(r"US:[0-9]{10}", entity_id):
            raise ValueError("automatic discovery currently supports US:10-digit-CIK issuers; ingest supported documents for other issuers")
        if type(max_filings) is not int or not 1 <= max_filings <= 12:
            raise ValueError("max_filings must be 1 to 12")
        deadline = time.monotonic() + 180
        cik = entity_id[3:]
        metadata = json.loads(_sec_get(f"/submissions/CIK{cik}.json"))
        if f"{int(metadata['cik']):010}" != cik:
            raise InsufficientEvidence("SEC issuer identity mismatch")
        recent = metadata.get("filings", {}).get("recent", {})
        selected = []
        for form, accession, filed in zip(recent.get("form", []), recent.get("accessionNumber", []), recent.get("filingDate", [])):
            if form not in {"10-K", "10-K/A", "10-Q", "10-Q/A"}:
                continue
            available = datetime.combine(datetime.fromisoformat(filed).date() + timedelta(days=1),
                                         datetime.min.time(), ZoneInfo("America/New_York")).astimezone(timezone.utc)
            if available <= cutoff and re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession):
                selected.append((filed, accession))
        selected = sorted(set(selected), reverse=True)[:max_filings]
        if not selected:
            raise InsufficientEvidence("no eligible recent filings by cutoff; older submissions files are not automatically backfilled")
        if time.monotonic() >= deadline: raise ProviderUnavailable("filing sync deadline exceeded")
        body = _sec_get(f"/api/xbrl/companyfacts/CIK{cik}.json")
        company = json.loads(body)
        if f"{int(company['cik']):010}" != cik:
            raise InsufficientEvidence("SEC financial-data identity mismatch")
        imports, gaps = [], []
        for _, accession in reversed(selected):
            if time.monotonic() >= deadline: raise ProviderUnavailable("filing sync deadline exceeded")
            doc = {"market": "US", "entity_id": entity_id, "entity_name": company["entityName"],
                   "accession": accession, "content_base64": base64.b64encode(body).decode(),
                   "source_url": f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"}
            try:
                imports.append(self._import(owner, doc, as_of))
            except InsufficientEvidence:
                gaps.append({"accession": accession, "reason": "Supported source-bound facts unavailable; no values guessed"})
        if not imports:
            raise InsufficientEvidence("no supported facts extracted from discovered filings")
        return {"imports": imports, "updated_fact_ids": [fid for item in imports if not item["duplicate"] for fid in item["fact_ids"]],
                "thesis_updates": self._update_theses(owner, entity_id, as_of),
                "discovery": {"provider": "SEC", "entity_id": entity_id, "selected_accessions": [a for _, a in selected],
                              "gaps": gaps, "fetched_at": _now()},
                "warnings": ["Recent submissions only; coverage is bounded. Filed-date availability is conservative, not intraday."]}

    def watch_company_filings(self, owner, entity_id, thesis_id, interval_minutes=60):
        owner = _text(owner, "owner")
        state = self.theses.get_thesis(owner, thesis_id)
        if state["thesis"]["entity_id"] != entity_id or not re.fullmatch(r"US:[0-9]{10}", entity_id):
            raise ValueError("watch must match an owned US issuer thesis")
        if type(interval_minutes) is not int or not 15 <= interval_minutes <= 10080:
            raise ValueError("interval_minutes must be from 15 to 10080")
        with self.store._connection() as db:
            self._schema(db)
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT id FROM desk_watches WHERE owner=? AND entity_id=? AND thesis_id=?", (owner, entity_id, thesis_id)).fetchone()
            if old:
                return {"id": old["id"], "duplicate": True, "worker_required": True}
            if db.execute("SELECT count(*) FROM desk_watches WHERE owner=?", (owner,)).fetchone()[0] >= 25:
                raise ValueError("watch limit reached (25 per owner)")
            wid = str(uuid.uuid4())
            db.execute("INSERT INTO desk_watches VALUES (?,?,?,?,?,?,NULL,NULL)",
                       (owner, wid, entity_id, thesis_id, interval_minutes, _now()))
        return {"id": wid, "duplicate": False, "worker_required": True}

    def list_filing_watches(self, owner):
        owner = _text(owner, "owner")
        with self.store._connection() as db:
            self._schema(db)
            rows = db.execute("SELECT * FROM desk_watches WHERE owner=? ORDER BY id", (owner,)).fetchall()
        return {"watches": [{k: json.loads(row[k]) if k == "last_result" and row[k] else row[k]
                             for k in row.keys() if k != "owner"} for row in rows]}

    def poll_filing_watches(self, owner, as_of):
        owner = _text(owner, "owner")
        _time(as_of)
        results = []
        attempted = []
        for _ in range(3):
            now = datetime.now(timezone.utc)
            with self.store._connection() as db:
                self._schema(db)
                db.execute("BEGIN IMMEDIATE")
                # Excluding attempted IDs prevents an expired/failed lease from being retried in this poll.
                rows = db.execute("SELECT * FROM desk_watches WHERE owner=? AND next_check<=? AND (lease_until IS NULL OR lease_until<?) ORDER BY next_check", (owner, now.isoformat(), now.isoformat())).fetchall()
                row = next((dict(r) for r in rows if r['id'] not in attempted), None)
                if row is None: break
                lease = (now + timedelta(minutes=10)).isoformat()
                db.execute("UPDATE desk_watches SET lease_until=? WHERE owner=? AND id=?", (lease,owner,row['id']))
            attempted.append(row['id'])
            try:
                try:
                    update = self.sync_company_filings(owner, row['entity_id'], as_of)
                    result = {'watch_id': row['id'], 'status': 'checked', 'checked_at': _now(), 'new_fact_count': len(update['updated_fact_ids']), 'thesis_updates': update['thesis_updates'], 'discovery': update['discovery']}
                except Exception:
                    result = {'watch_id': row['id'], 'status': 'failed', 'checked_at': _now(), 'error': 'Filing check failed; stored evidence and thesis history were preserved'}
                with self.store._connection() as db:
                    self._schema(db)
                    db.execute("BEGIN IMMEDIATE")
                    changed = db.execute("UPDATE desk_watches SET next_check=?,lease_until=NULL,last_result=? WHERE owner=? AND id=? AND lease_until=?", ((datetime.now(timezone.utc)+timedelta(minutes=row['interval_minutes'])).isoformat(),_body(result),owner,row['id'],lease)).rowcount
                if not changed:
                    result = {'watch_id': row['id'], 'status': 'lease_lost', 'error': 'Watch lease was lost; result was not recorded'}
                results.append(result)
            finally:
                with self.store._connection() as db:
                    self._schema(db)
                    db.execute("UPDATE desk_watches SET lease_until=NULL WHERE owner=? AND id=? AND lease_until=?", (owner,row['id'],lease))
        return {"results": results, "checked_count": len(results), "max_per_poll": 3}
