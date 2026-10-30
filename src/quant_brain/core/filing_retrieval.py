"""Bounded retrieval and immutable, owner-scoped storage of original filing bytes."""
from __future__ import annotations

import hashlib
import json
import math
import re
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.filing_fetch import allowed_filing_url, historical_filing_url, fetch_filing_result, FilingHTTPError, FilingAuthError
from quant_brain.core.filing_parser import MAX_BYTES
from quant_brain.core.financial_facts import ProviderUnavailable


def _now():
    return datetime.now(timezone.utc)


def _key(name, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError(f"invalid {name}")


def _date(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError
        return result.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("invalid retrieval timestamp") from None


class RetrievalError(ProviderUnavailable):
    def __init__(self, attempts):
        super().__init__("official filing retrieval failed")
        self.attempts = attempts


class ArchiveCapacityError(FactStoreError):
    code = 'archive_capacity_exceeded'


def _protected_hashes(db, owner):
    protected = set()
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ('fact_snapshots', 'desk_imports', 'processed_filings', 'discovery_proofs',
                  'filing_source_checks', 'filing_source_pins'):
        if table not in tables:
            continue
        columns = {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}
        if 'owner' not in columns:
            continue
        for column in ('payload', 'sha256'):
            if column in columns:
                for row in db.execute(f'SELECT "{column}" FROM "{table}" WHERE owner=?', (owner,)):
                    protected.update(re.findall(r'(?<![a-f0-9])[a-f0-9]{64}(?![a-f0-9])', str(row[0])))
    return protected


class RetrievalService:
    MAX_URLS = 4
    MAX_ATTEMPTS = 6
    MAX_SECONDS = 45.0
    MAX_RETRY_AFTER = 3.0
    MAX_ARCHIVES = 500
    MAX_OWNER_BYTES = 160 * 1024 * 1024

    def __init__(self, path=None):
        self.store = FactStore(path)
        for key, attribute, minimum, maximum in (
            ('QUANT_ARCHIVE_MAX_MIB','MAX_OWNER_BYTES',16,2048),
            ('QUANT_ARCHIVE_MAX_COUNT','MAX_ARCHIVES',10,5000)):
            raw = os.environ.get(key)
            if raw is not None:
                if not raw.isdecimal() or not minimum <= int(raw) <= maximum:
                    raise ValueError('Invalid local archive capacity configuration')
                setattr(self,attribute,int(raw)*(1024*1024 if attribute=='MAX_OWNER_BYTES' else 1))

    def _schema(self, db):
        # Separate table avoids silently interpreting older archive IDs as the new format.
        db.execute("""CREATE TABLE IF NOT EXISTS filing_originals_v2 (
            owner TEXT NOT NULL, entity_id TEXT NOT NULL, id TEXT NOT NULL,
            source_url TEXT, source_kind TEXT NOT NULL, final_url TEXT, first_retrieved_at TEXT NOT NULL,
            retrieved_at TEXT NOT NULL, sha256 TEXT NOT NULL, body BLOB NOT NULL,
            metadata_hash TEXT NOT NULL, PRIMARY KEY(owner, id))""")
        db.execute("CREATE INDEX IF NOT EXISTS filing_original_lookup_v2 ON filing_originals_v2(owner, entity_id, source_kind, source_url, retrieved_at)")

    def usage(self, owner):
        with self.store._connection() as db:
            self._schema(db)
            count, size = db.execute('SELECT count(*),COALESCE(sum(length(body)),0) FROM filing_originals_v2 WHERE owner=?', (owner,)).fetchone()
        return {'archives': count, 'bytes': size, 'max_archives': self.MAX_ARCHIVES,
                'max_bytes': self.MAX_OWNER_BYTES, 'remaining_bytes': max(0, self.MAX_OWNER_BYTES-size)}

    def _make_room(self, db, owner, incoming_bytes):
        # Only older, unreferenced official copies are disposable. Uploaded bytes,
        # imported evidence, processing chains and feed publication proofs survive.
        protected = _protected_hashes(db, owner)
        rows = db.execute('SELECT id,sha256,entity_id,source_url,source_kind,retrieved_at,length(body) AS bytes FROM filing_originals_v2 WHERE owner=? ORDER BY retrieved_at DESC,id DESC', (owner,)).fetchall()
        count, size, latest = len(rows), sum(r['bytes'] for r in rows), set()
        candidates = []
        for row in rows:
            key = (row['entity_id'], row['source_url'], row['source_kind'])
            newest = key not in latest
            latest.add(key)
            if (not newest and row['source_kind']=='official_filing'
                    and (_now()-_date(row['retrieved_at'])).total_seconds() > 86400
                    and row['id'] not in protected and row['sha256'] not in protected):
                candidates.append(row)
        for row in reversed(candidates):
            if count < self.MAX_ARCHIVES and size+incoming_bytes <= self.MAX_OWNER_BYTES:
                break
            db.execute('DELETE FROM filing_originals_v2 WHERE owner=? AND id=?', (owner,row['id']))
            count -= 1
            size -= row['bytes']
        if count >= self.MAX_ARCHIVES or size+incoming_bytes > self.MAX_OWNER_BYTES:
            raise ArchiveCapacityError('Local filing archive is full; retained evidence was preserved. Export a backup and review local storage before retrying.')

    @staticmethod
    def _hash_fields(fields):
        return hashlib.sha256(json.dumps(fields, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()

    def _decode_row(self, row):
        try:
            body, source_url, kind = row["body"], row["source_url"], row["source_kind"]
            if not isinstance(body, bytes) or not body or len(body) > MAX_BYTES:
                raise ValueError
            if kind not in ("official_filing", "uploaded_filing"):
                raise ValueError
            if kind == "official_filing":
                if not historical_filing_url(source_url) or len(source_url) > 2048:
                    raise ValueError
            elif source_url is not None and (not isinstance(source_url, str) or len(source_url) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in source_url)):
                raise ValueError
            final_url = row["final_url"]
            if final_url is not None and (kind != "official_filing" or not historical_filing_url(final_url) or len(final_url) > 2048):
                raise ValueError
            first, last = _date(row["first_retrieved_at"]), _date(row["retrieved_at"])
            if first > last or first.isoformat() != row["first_retrieved_at"] or last.isoformat() != row["retrieved_at"]:
                raise ValueError
            digest = hashlib.sha256(body).hexdigest()
            identity = self._hash_fields([row["entity_id"], kind, source_url, digest])
            meta = self._hash_fields([row["owner"], row["entity_id"], identity, kind, source_url, final_url, row["first_retrieved_at"], row["retrieved_at"], digest])
            if digest != row["sha256"] or identity != row["id"] or meta != row["metadata_hash"]:
                raise ValueError
        except (ValueError, TypeError, KeyError, IndexError):
            raise FactStoreError("corrupted original filing archive") from None
        return body, {"archive_id": row["id"], "entity_id": row["entity_id"], "source_url": source_url,
                      "source_kind": kind, "final_url": final_url, "first_retrieved_at": row["first_retrieved_at"],
                      "retrieved_at": row["retrieved_at"], "sha256": digest}

    def archive(self, owner, entity_id, body, source_url=None, retrieved_at=None, *, origin="official_filing", final_url=None):
        _key("owner", owner)
        _key("entity_id", entity_id)
        if origin not in ("official_filing", "uploaded_filing"):
            raise ValueError("invalid filing origin")
        if origin == "official_filing":
            if not allowed_filing_url(source_url) or len(source_url) > 2048:
                raise ValueError("invalid official filing URL")
        elif source_url is not None and (not isinstance(source_url, str) or len(source_url) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in source_url)):
            raise ValueError("invalid uploaded filing source")
        if final_url is not None and (origin != "official_filing" or not allowed_filing_url(final_url) or len(final_url) > 2048):
            raise ValueError("invalid final filing URL")
        if not isinstance(body, bytes) or not body or len(body) > MAX_BYTES:
            raise ValueError("invalid filing bytes")
        when = _date(retrieved_at).isoformat() if retrieved_at is not None else _now().isoformat()
        digest = hashlib.sha256(body).hexdigest()
        archive_id = self._hash_fields([entity_id, origin, source_url, digest])
        with self.store._connection() as db:
            self._schema(db)
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM filing_originals_v2 WHERE owner=? AND id=?", (owner, archive_id)).fetchone()
            if prior:
                prior_body, metadata = self._decode_row(prior)
                if prior_body != body or metadata["entity_id"] != entity_id or metadata["source_url"] != source_url or metadata["source_kind"] != origin:
                    raise FactStoreError("corrupted original filing archive")
                # Older observations cannot move the verification timestamp backwards.
                if _date(when) > _date(metadata["retrieved_at"]):
                    final = final_url if final_url is not None else metadata["final_url"]
                    meta = self._hash_fields([owner, entity_id, archive_id, origin, source_url, final, metadata["first_retrieved_at"], when, digest])
                    db.execute("UPDATE filing_originals_v2 SET retrieved_at=?, final_url=?, metadata_hash=? WHERE owner=? AND id=?", (when, final, meta, owner, archive_id))
                return archive_id
            count, size = db.execute("SELECT COUNT(*),COALESCE(SUM(length(body)),0) FROM filing_originals_v2 WHERE owner=?", (owner,)).fetchone()
            if count >= self.MAX_ARCHIVES or size + len(body) > self.MAX_OWNER_BYTES:
                self._make_room(db, owner, len(body))
            meta = self._hash_fields([owner, entity_id, archive_id, origin, source_url, final_url, when, when, digest])
            db.execute("INSERT INTO filing_originals_v2 VALUES (?,?,?,?,?,?,?,?,?,?,?)", (owner, entity_id, archive_id, source_url, origin, final_url, when, when, digest, body, meta))
        return archive_id

    def read(self, owner, entity_id, archive_id):
        _key("owner", owner)
        _key("entity_id", entity_id)
        _key("archive_id", archive_id)
        with self.store._connection() as db:
            self._schema(db)
            row = db.execute("SELECT * FROM filing_originals_v2 WHERE owner=? AND entity_id=? AND id=?", (owner, entity_id, archive_id)).fetchone()
        if row is None:
            raise KeyError("filing archive not found")
        return self._decode_row(row)

    def _cached(self, owner, entity_id, urls, max_age_hours):
        now = _now()
        with self.store._connection() as db:
            self._schema(db)
            rows = db.execute("SELECT * FROM filing_originals_v2 WHERE owner=? AND entity_id=? AND source_kind='official_filing' AND source_url IN (%s) ORDER BY retrieved_at DESC" % ",".join("?" for _ in urls), (owner, entity_id, *urls)).fetchall()
        for row in rows:
            body, metadata = self._decode_row(row)
            age = (now - _date(metadata["retrieved_at"])).total_seconds()
            if 0 <= age <= max_age_hours * 3600:
                return body, metadata
        return None

    @staticmethod
    def _delay(header):
        if not header:
            return 0.25
        try:
            seconds = float(header)
        except (ValueError, TypeError):
            try:
                seconds = (parsedate_to_datetime(header) - _now()).total_seconds()
            except (ValueError, TypeError, OverflowError):
                return 0.25
        return (max(0.0, seconds) if seconds <= RetrievalService.MAX_RETRY_AFTER else None) if math.isfinite(seconds) else None

    def retrieve(self, owner, entity_id, urls, *, max_age_hours=24, allow_stale=False, deadline=None):
        _key("owner", owner)
        _key("entity_id", entity_id)
        if (not isinstance(urls, (list, tuple)) or not 1 <= len(urls) <= self.MAX_URLS or
            any(not isinstance(u, str) or len(u) > 2048 or not allowed_filing_url(u) for u in urls) or len(set(urls)) != len(urls)):
            raise ValueError("expected a finite list of distinct reviewed official URLs")
        if isinstance(max_age_hours, bool) or not isinstance(max_age_hours, (int, float)) or not math.isfinite(max_age_hours) or not 0 < max_age_hours <= 24 * 365:
            raise ValueError("max_age_hours must be positive and at most one year")
        if not isinstance(allow_stale, bool):
            raise ValueError("allow_stale must be boolean")
        if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline)):
            raise ValueError("deadline must be a finite monotonic timestamp")
        local_deadline = time.monotonic() + self.MAX_SECONDS
        deadline = min(deadline, local_deadline) if deadline is not None else local_deadline
        attempts = []
        for url in urls:
            for retry in range(2):
                if len(attempts) >= self.MAX_ATTEMPTS or time.monotonic() >= deadline:
                    break
                try:
                    body, final_url = fetch_filing_result(url, deadline=deadline)
                    attempts.append({"url": url, "outcome": "success"})
                    retrieved_at = _now().isoformat()
                    archive_id = self.archive(owner, entity_id, body, url, retrieved_at, final_url=final_url)
                    return body, {"archive_id": archive_id, "source_url": url, "final_url": final_url,
                                  "retrieved_at": retrieved_at, "sha256": hashlib.sha256(body).hexdigest(),
                                  "stale": False, "attempts": attempts}
                except FilingAuthError as exc:
                    attempts.append({"url": url, "outcome": "access_denied", "status": exc.status})
                    exc.attempts = attempts
                    raise
                except FilingHTTPError as exc:
                    transient = exc.status == 429 or 500 <= exc.status <= 599
                    attempts.append({"url": url, "outcome": "transient" if transient else "http_error", "status": exc.status})
                    delay = self._delay(exc.retry_after)
                except ProviderUnavailable:
                    transient, delay = True, 0.25
                    attempts.append({"url": url, "outcome": "network_error"})
                if not transient or retry or delay is None or len(attempts) >= self.MAX_ATTEMPTS:
                    break
                if time.monotonic() + delay >= deadline:
                    break
                time.sleep(delay)
        if allow_stale:
            cached = self._cached(owner, entity_id, urls, max_age_hours)
            if cached:
                body, receipt = cached
                receipt.update(stale=True, attempts=attempts)
                return body, receipt
        raise RetrievalError(attempts)
