"""Owner-scoped reviewed filing links and honest source-check status.

Configured links cover only the supplied documents. They are not an issuer-wide
discovery feed. Retrieval time, publication time and financial period stay separate.
"""
from __future__ import annotations

import json
import hashlib
from datetime import datetime, timezone

from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.filing_fetch import allowed_filing_url, historical_filing_url
from quant_brain.core.filing_service import Document
from quant_brain.core.filing_parser import timestamp
from quant_brain.core.thesis_service import _text


class FilingSources:
    def __init__(self, path=None):
        self.store = FactStore(path)

    @staticmethod
    def _schema(db):
        db.executescript("""
            CREATE TABLE IF NOT EXISTS filing_source_config (
                owner TEXT NOT NULL, entity_id TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(owner, entity_id));
            CREATE TABLE IF NOT EXISTS filing_source_checks (
                owner TEXT NOT NULL, entity_id TEXT NOT NULL, payload TEXT NOT NULL,
                last_live_success TEXT, PRIMARY KEY(owner, entity_id));
            CREATE TABLE IF NOT EXISTS filing_source_pins (
                owner TEXT NOT NULL, entity_id TEXT NOT NULL, source_key TEXT NOT NULL,
                sha256 TEXT NOT NULL, PRIMARY KEY(owner,entity_id,source_key));
        """)

    def configure(self, owner, entity_id, documents):
        owner, entity_id = _text(owner, "owner"), _text(entity_id, "entity_id")
        if not entity_id.startswith(("US:", "IN:")):
            raise ValueError("entity_id must identify a US or Indian issuer")
        if not isinstance(documents, list) or len(documents) > 4:
            raise ValueError("supply zero to four official filing links; an empty list removes the links")
        parsed = []
        urls = set()
        for raw in documents:
            doc = Document.model_validate(raw)
            if not doc.url or doc.content_base64 or not allowed_filing_url(doc.url):
                raise ValueError("configured sources require reviewed official HTTPS filing URLs")
            if doc.entity_id != entity_id or doc.market != entity_id[:2] or not doc.entity_name:
                raise ValueError("every source needs the same issuer ID, market and explicit company name")
            if not doc.available_at or not doc.expected_period_end:
                raise ValueError("configured reports require known available_at and expected_period_end; rolling URLs cannot reuse old publication metadata")
            if timestamp(doc.available_at).date() < doc.expected_period_end:
                raise ValueError("report availability cannot precede expected_period_end")
            if doc.source_url and doc.source_url != doc.url:
                raise ValueError("source_url must match url")
            if doc.url in urls:
                raise ValueError("duplicate filing source URL")
            urls.add(doc.url)
            parsed.append(doc.model_dump(mode="json", exclude_none=True))
        with self.store._connection() as db:
            self._schema(db)
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM filing_source_config WHERE owner=? AND entity_id=?", (owner, entity_id)).fetchone():
                if db.execute("SELECT COUNT(*) FROM filing_source_config WHERE owner=?", (owner,)).fetchone()[0] >= 50:
                    raise ValueError("configured issuer limit reached (50 per owner)")
            db.execute("INSERT INTO filing_source_config VALUES (?,?,?) ON CONFLICT(owner,entity_id) DO UPDATE SET payload=excluded.payload",
                       (owner, entity_id, json.dumps(parsed, sort_keys=True)))
        return {"entity_id": entity_id, "documents": parsed,
                "coverage": "configured_documents_only", "warnings": [
                    "Links are caller-selected. Company identity and extracted facts still require review.",
                    "These links do not discover new report URLs automatically."]}

    def documents(self, owner, entity_id):
        owner, entity_id = _text(owner, "owner"), _text(entity_id, "entity_id")
        with self.store._connection() as db:
            self._schema(db)
            row = db.execute("SELECT payload FROM filing_source_config WHERE owner=? AND entity_id=?", (owner, entity_id)).fetchone()
        if not row:
            return []
        try:
            docs = json.loads(row["payload"])
            if not isinstance(docs, list) or len(docs) > 4:
                raise ValueError
            for raw in docs:
                doc = Document.model_validate(raw)
                if doc.entity_id != entity_id or not doc.url or not historical_filing_url(doc.url) or doc.content_base64:
                    raise ValueError
            return docs
        except (ValueError, TypeError):
            raise FactStoreError("configured filing sources are unreadable") from None

    def record(self, owner, entity_id, result):
        owner, entity_id = _text(owner, "owner"), _text(entity_id, "entity_id")
        payload = json.dumps(result, sort_keys=True, allow_nan=False)
        if len(payload.encode()) > 64 * 1024:
            raise ValueError("source check result exceeds its limit")
        live = result["checked_at"] if result["status"] in {"live_checked", "partial",'checked_no_updates'} else None
        with self.store._connection() as db:
            self._schema(db)
            db.execute("INSERT INTO filing_source_checks VALUES (?,?,?,?) ON CONFLICT(owner,entity_id) DO UPDATE SET payload=excluded.payload,last_live_success=COALESCE(excluded.last_live_success,filing_source_checks.last_live_success)",
                       (owner, entity_id, payload, live))

    def guard_in(self, db, owner, entity_id, document, digest, *, read_only=False):
        """Pin exact dated documents in the same transaction as their financial facts."""
        # Changing extraction pages, a currency hint or spelling must not let a
        # replaced document inherit an older publication timestamp.
        vintage = [entity_id, document['url'], timestamp(document['available_at']).isoformat(),
                   document['expected_period_end']]
        key = hashlib.sha256(json.dumps(vintage, separators=(",", ":")).encode()).hexdigest()
        row = db.execute("SELECT sha256 FROM filing_source_pins WHERE owner=? AND entity_id=? AND source_key=?", (owner, entity_id, key)).fetchone()
        if row and row['sha256'] != digest:
            raise ValueError("Configured document bytes changed. Review the revision and update its publication/accession/period metadata before importing")
        if not row and not read_only:
            if db.execute("SELECT count(*) FROM filing_source_pins WHERE owner=?", (owner,)).fetchone()[0] >= 500:
                raise ValueError("source revision pin limit reached (500 per owner)")
            db.execute("INSERT INTO filing_source_pins VALUES (?,?,?,?)", (owner, entity_id, key, digest))

    def status(self, owner, entity_id):
        documents = self.documents(owner, entity_id)
        with self.store._connection() as db:
            self._schema(db)
            row = db.execute("SELECT payload,last_live_success FROM filing_source_checks WHERE owner=? AND entity_id=?", (owner, entity_id)).fetchone()
        try:
            last = json.loads(row["payload"]) if row else None
        except (ValueError, TypeError):
            raise FactStoreError("filing source status is unreadable") from None
        facts = self.store.list_facts(owner, entity_id=entity_id)
        now = datetime.now(timezone.utc)
        success = row["last_live_success"] if row else None
        age = max(0, (now - datetime.fromisoformat(success)).total_seconds()) if success else None
        return {"entity_id": entity_id, "documents": documents, "last_check": last,
                "last_successful_live_check_at": success, "seconds_since_live_check": age,
                "stored_fact_count": len(facts),
                "latest_reported_period": max((f.period_end.isoformat() for f in facts), default=None),
                "latest_fact_available_at": max((f.available_at.isoformat() for f in facts if f.available_at), default=None),
                "coverage": "SEC_recent_and_configured_documents" if entity_id.startswith("US:") else "configured_documents_only",
                "warnings": ["A recent download does not establish that all issuer disclosures are current.",
                             "Retrieval times, disclosure availability and reported periods are different dates."]+
                            (["A retained source URL is outside the current fetch allowlist; review its configuration. Existing originals remain readable."] if any(not allowed_filing_url(d['url']) for d in documents) else [])}
