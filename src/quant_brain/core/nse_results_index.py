"""Record every entry of NSE's Integrated Filing (Financials) feed into a local index.

The feed lists the latest results filings across all issuers and holds only a
few hours of entries. Recording every entry each time the feed is read builds a
free, account-less index of results documents going forward, so later history
loads need no search. The index stores public feed metadata per owner; it never
stores document bytes or financial facts. Recording uses the normal
permission-checked downloader (QUANT_EXCHANGE_FETCH_ENABLED=1).
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from quant_brain.core.fact_store import FactStore
from quant_brain.core.thesis_service import _text

FEED_URL = "https://nsearchives.nseindia.com/content/RSS/Integrated_Filing_Financials.xml"
_LINK = re.compile(r"https://nsearchives\.nseindia\.com/corporate/xbrl/[A-Za-z0-9_]{1,200}\.xml")
MAX_ROWS_PER_OWNER = 20000
MAX_FEED_BYTES = 1024 * 1024


def name_key(name: str) -> str:
    """Issuer names compared without case, punctuation or a trailing legal suffix."""
    words = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower()).split()
    while words and words[-1] in {"limited", "ltd"}:
        words.pop()
    return " ".join(words)


class NSEResultsIndex:
    def __init__(self, path=None):
        self.store = FactStore(path)

    @staticmethod
    def _schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS nse_results_index (
            owner TEXT NOT NULL, url TEXT NOT NULL, title TEXT NOT NULL, title_key TEXT NOT NULL,
            published_at TEXT NOT NULL, first_seen TEXT NOT NULL, feed_sha256 TEXT NOT NULL,
            PRIMARY KEY(owner, url))""")
        db.execute("CREATE INDEX IF NOT EXISTS nse_results_index_name ON nse_results_index(owner, title_key)")

    def record(self, owner, *, _fetch=None) -> dict:
        """Read the feed once and store every new results entry; returns counts only."""
        from quant_brain.core.filing_fetch import fetch_filing_result
        owner = _text(owner, "owner")
        body, _final = (_fetch or fetch_filing_result)(FEED_URL, max_bytes=MAX_FEED_BYTES)
        if len(body) > MAX_FEED_BYTES or b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
            raise ValueError("unsupported or oversized NSE feed")
        try:
            root = ET.fromstring(body)
        except ET.ParseError as exc:
            raise ValueError("NSE feed is not valid RSS") from exc
        digest, now = hashlib.sha256(body).hexdigest(), datetime.now(timezone.utc)
        rows = []
        for item in root.iter("item"):
            title = " ".join((item.findtext("title") or "").split())[:300]
            link = (item.findtext("link") or "").strip()
            stamp = (item.findtext("pubDate") or "").strip()
            if not title or not _LINK.fullmatch(link):
                continue
            try:
                published = datetime.strptime(stamp, "%d-%b-%Y %H:%M:%S").replace(tzinfo=ZoneInfo("Asia/Kolkata"))
            except ValueError:
                continue
            if published.astimezone(timezone.utc) > now:
                continue
            rows.append((owner, link, title, name_key(title), published.astimezone(timezone.utc).isoformat(), now.isoformat(), digest))
        added = 0
        with self.store._connection() as db:
            self._schema(db)
            db.execute("BEGIN IMMEDIATE")
            for row in rows:
                added += db.execute("INSERT OR IGNORE INTO nse_results_index VALUES (?,?,?,?,?,?,?)", row).rowcount
            excess = db.execute("SELECT count(*) FROM nse_results_index WHERE owner=?", (owner,)).fetchone()[0] - MAX_ROWS_PER_OWNER
            if excess > 0:
                db.execute("""DELETE FROM nse_results_index WHERE owner=? AND url IN (
                    SELECT url FROM nse_results_index WHERE owner=? ORDER BY published_at LIMIT ?)""", (owner, owner, excess))
        return {"entries_in_feed": len(rows), "new_entries": added, "feed_sha256": digest, "checked_at": now.isoformat()}

    def lookup(self, owner, entity_name, limit=24) -> list[dict]:
        owner = _text(owner, "owner")
        key = name_key(entity_name)
        if not key:
            return []
        with self.store._connection() as db:
            self._schema(db)
            found = db.execute("""SELECT url, title, published_at, first_seen FROM nse_results_index
                                  WHERE owner=? AND title_key=? ORDER BY published_at DESC LIMIT ?""",
                               (owner, key, limit)).fetchall()
        return [dict(row) for row in found]
