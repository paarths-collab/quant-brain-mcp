"""Owner-scoped listing identities, separate from stable financial issuer IDs."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import sqlite3

from quant_brain.core.fact_store import FactStore

EXCHANGES = {"NSE": ("NSE", "IN"), "NYSE": ("US", "US"), "NASDAQ": ("US", "US")}


def validate_listing(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Listing must be an object")
    item = dict(value)
    exchange = item.get("exchange")
    if exchange not in EXCHANGES:
        raise ValueError("Unsupported listing exchange")
    market, country = EXCHANGES[exchange]
    if item.get("market") != market or item.get("country") != country:
        raise ValueError("Listing market/country does not match its exchange")
    symbol = item.get("symbol")
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9.&-]{0,39}", symbol):
        raise ValueError("Invalid listing symbol")
    if item.get("listing_id") != f"{exchange}:{symbol}":
        raise ValueError("Listing ID must identify its exact exchange and symbol")
    entity = item.get("entity_id", "")
    pattern = r"IN:[A-Z0-9._&-]{1,80}" if market == "NSE" else r"US:[0-9]{10}"
    if not isinstance(entity, str) or not re.fullmatch(pattern, entity):
        raise ValueError("Issuer ID does not match the listing market")
    if item.get("security_type") != "EQUITY":
        raise ValueError("Only supported company equities can be registered")
    if item.get("identity_status") != "resolved":
        raise ValueError("Listing identity must be structurally resolved; its verification basis is separate")
    providers = item.get("provider_symbols")
    if not isinstance(providers, dict) or (not providers and item.get("identity_basis") != "user_supplied") or any(
        not isinstance(k, str) or not isinstance(v, str) or not v or len(v) > 80
        for k, v in providers.items()
    ):
        raise ValueError("Explicit provider-symbol mappings are required")
    yahoo = providers.get("yahoo")
    if yahoo and ((market == "NSE" and yahoo != symbol + ".NS") or
                  (market == "US" and (yahoo.endswith((".NS", ".BO")) or ":" in yahoo))):
        raise ValueError("Provider mapping crosses market boundaries")
    if not isinstance(item.get("source_url"), str) or not (item["source_url"].startswith("https://") or (item.get("identity_basis") == "user_supplied" and item["source_url"] == "urn:quant-brain:user-supplied")):
        raise ValueError("Listing source URL is required")
    try:
        observed = datetime.fromisoformat(item["retrieved_at"].replace("Z", "+00:00"))
        if observed.tzinfo is None:
            raise ValueError()
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Listing retrieval time must be timezone-aware") from None
    if item.get("share_class") is not None and not isinstance(item["share_class"], str):
        raise ValueError("Share class must be supplied text or unknown")
    item.setdefault("share_class", None)
    item.setdefault("currency", None)
    item["schema_version"] = "1.0"
    return item


class ListingStore:
    def __init__(self, path=None):
        self.store = FactStore(path)

    @staticmethod
    def schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS market_listings (
            owner TEXT NOT NULL, listing_id TEXT NOT NULL, entity_id TEXT NOT NULL,
            market TEXT NOT NULL, symbol TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(owner, listing_id))""")

    @staticmethod
    def _owner(owner):
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("Authenticated owner required")

    def put(self, owner, listing):
        self._owner(owner)
        item = validate_listing(listing)
        with self.store._connection() as db:
            self.schema(db)
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT entity_id,payload FROM market_listings WHERE owner=? AND listing_id=?",
                               (owner, item["listing_id"])).fetchone()
            if prior and prior[0] != item["entity_id"]:
                raise ValueError("Listing issuer changed; explicit reviewed remapping is required")
            if prior:
                old = json.loads(prior[1])
                for key in ("security_id", "isin"):
                    if old.get(key) and item.get(key) and old[key] != item[key]:
                        raise ValueError("Listing security identifier changed; explicit reviewed remapping is required")
            db.execute("""INSERT INTO market_listings VALUES (?,?,?,?,?,?)
                ON CONFLICT(owner,listing_id) DO UPDATE SET payload=excluded.payload""",
                (owner, item["listing_id"], item["entity_id"], item["market"], item["symbol"], json.dumps(item)))
        return item

    def get(self, owner, listing_id):
        self._owner(owner)
        path = self.store.path
        if not path.is_file():
            return None
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='market_listings' AND type='table'").fetchone():
                return None
            row = db.execute("SELECT payload FROM market_listings WHERE owner=? AND listing_id=?", (owner, listing_id)).fetchone()
        finally:
            db.close()
        return json.loads(row[0]) if row else None

    def search(self, owner, market, query="", limit=50, offset=0):
        self._owner(owner)
        if market not in {"NSE", "US"} or not isinstance(query, str) or len(query) > 200:
            raise ValueError("Invalid listing search")
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise ValueError("Invalid pagination")
        with self.store._connection() as db:
            self.schema(db)
            rows = db.execute("SELECT payload FROM market_listings WHERE owner=? AND market=? ORDER BY listing_id",
                              (owner, market)).fetchall()
        items = [json.loads(row[0]) for row in rows]
        matches = [x for x in items if query.casefold() in
                   (x["listing_id"] + " " + x.get("name", "") + " " + x["entity_id"]).casefold()]
        return {"listings": matches[offset:offset + limit], "total_matches": len(matches),
                "next_offset": offset + limit if offset + limit < len(matches) else None}


    def register_local(self, owner, listings):
        """Atomically register user assertions without pretending to verify a provider."""
        self._owner(owner)
        if not isinstance(listings, list) or not 1 <= len(listings) <= 100:
            raise ValueError("Supply 1–100 local listings")
        allowed = {"exchange", "symbol", "entity_id", "security_type", "name", "currency", "source_url", "security_id", "share_class"}
        items = []
        for supplied in listings:
            if not isinstance(supplied, dict) or set(supplied) - allowed:
                raise ValueError("Unsupported local listing fields")
            exchange = supplied.get("exchange")
            if exchange not in EXCHANGES:
                raise ValueError("Supported exchanges are NSE, NYSE and NASDAQ")
            market, country = EXCHANGES[exchange]
            for key in ("name", "security_id", "share_class"):
                if supplied.get(key) is not None and (not isinstance(supplied[key], str) or len(supplied[key]) > 200):
                    raise ValueError("Listing text fields must be bounded strings")
            currency = supplied.get("currency")
            if currency is not None and (not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)):
                raise ValueError("Currency must be a supplied ISO-style code or null")
            item = validate_listing({**supplied, "listing_id": f"{exchange}:{supplied.get('symbol', '')}",
                "market": market, "country": country, "provider_symbols": {},
                "identity_status": "resolved", "identity_basis": "user_supplied",
                "verification_status": "unverified", "source_url": supplied.get("source_url") or "urn:quant-brain:user-supplied",
                "retrieved_at": datetime.now(timezone.utc).isoformat()})
            items.append(item)
        if len({x["listing_id"] for x in items}) != len(items):
            raise ValueError("Duplicate listing IDs in batch")
        with self.store._connection() as db:
            self.schema(db)
            db.execute("BEGIN IMMEDIATE")
            for item in items:
                prior = db.execute("SELECT payload FROM market_listings WHERE owner=? AND listing_id=?", (owner, item["listing_id"])).fetchone()
                if prior:
                    old = json.loads(prior[0])
                    if old.get("identity_basis") != "user_supplied":
                        raise ValueError("Local registration cannot overwrite a provider-confirmed listing")
                    if old["entity_id"] != item["entity_id"] or (old.get("security_id") and item.get("security_id") != old["security_id"]):
                        raise ValueError("Existing issuer/security mapping requires explicit reviewed remapping")
                db.execute("INSERT INTO market_listings VALUES (?,?,?,?,?,?) ON CONFLICT(owner,listing_id) DO UPDATE SET payload=excluded.payload",
                           (owner,item["listing_id"],item["entity_id"],item["market"],item["symbol"],json.dumps(item)))
        return {"status": "complete", "listings": items, "coverage": "user_supplied_local_catalog",
                "verification_status": "unverified", "network_used": False,
                "unknowns": ["User-supplied identity and source association are not independently verified; registration does not establish market-data or financial coverage."]}
