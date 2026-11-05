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

from quant_brain.core.company_financials import CompanyFinancials, period_class
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence, ProviderUnavailable, ProviderAuthFailed, ProviderRateLimited, FactContractError
from quant_brain.core.thesis_service import ThesisService, _time, _text
from quant_brain.core.thesis_engine import Rule, evaluate_rules
from quant_brain.core.sec_rate_limit import acquire_sec_slot
from quant_brain.core.filing_retrieval import ArchiveCapacityError

_SEC_LOCK = threading.Lock()
_SEC_LAST = 0.0


def _now():
    return datetime.now(timezone.utc).isoformat()


def _body(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _hash(value):
    return hashlib.sha256(_body(value).encode()).hexdigest()


class SECIdentificationRequired(ValueError):
    code='sec_identification_required'


def _sec_get(path):
    """Fixed-origin SEC requests with identification, finite retries and a shared deadline."""
    from email.utils import parsedate_to_datetime
    import math

    global _SEC_LAST
    contact = os.getenv("QUANT_SEC_USER_AGENT", "")
    if not 10 <= len(contact) <= 250 or any(c in contact for c in "\r\n"):
        raise SECIdentificationRequired("Set QUANT_SEC_USER_AGENT to an application name and public contact before SEC sync")
    if not isinstance(path, str) or not re.fullmatch(r"/(?:submissions/CIK[0-9]{10}|api/xbrl/companyfacts/CIK[0-9]{10})\.json", path):
        raise ValueError("unsupported SEC endpoint")
    deadline = time.monotonic() + 35
    if not _SEC_LOCK.acquire(timeout=max(0, deadline - time.monotonic())):
        raise ProviderUnavailable("SEC request deadline exceeded")
    try:
        for attempt in range(2):
            left = deadline - time.monotonic()
            throttle = max(0, .3 - (time.monotonic() - _SEC_LAST))
            if left <= throttle:
                raise ProviderUnavailable("SEC request deadline exceeded")
            if throttle:
                time.sleep(throttle)
            left = deadline - time.monotonic()
            if left <= 0:
                raise ProviderUnavailable("SEC request deadline exceeded")
            acquire_sec_slot(deadline)
            left = deadline - time.monotonic()
            if left <= 0:
                raise ProviderUnavailable("SEC request deadline exceeded")
            _SEC_LAST = time.monotonic()
            retry_after = None
            try:
                with httpx.Client(timeout=httpx.Timeout(min(5.0, left)), follow_redirects=False, trust_env=False) as client:
                    with client.stream("GET", "https://data.sec.gov" + path,
                                       headers={"User-Agent": contact, "Accept-Encoding": "identity"}) as response:
                        status = response.status_code
                        if status in (401, 403):
                            raise ProviderAuthFailed("SEC denied access")
                        if status == 429:
                            error = ProviderRateLimited("SEC rate limited the request")
                        elif 500 <= status <= 599:
                            error = ProviderUnavailable("SEC source unavailable")
                        elif status != 200:
                            raise ProviderUnavailable("SEC source did not return a document")
                        else:
                            chunks, total = [], 0
                            for chunk in response.iter_bytes():
                                if time.monotonic() >= deadline:
                                    raise ProviderUnavailable("SEC request deadline exceeded")
                                total += len(chunk)
                                if total > 20 * 1024 * 1024:
                                    raise ValueError("SEC response exceeds 20 MiB")
                                chunks.append(chunk)
                            if time.monotonic() >= deadline:
                                raise ProviderUnavailable("SEC request deadline exceeded")
                            return b"".join(chunks)
                        retry_after = response.headers.get("Retry-After")
            except httpx.TransportError:
                error = ProviderUnavailable("SEC retrieval failed")
            except (ValueError, ProviderAuthFailed, ProviderRateLimited, ProviderUnavailable):
                raise
            except Exception as exc:
                raise ProviderUnavailable("SEC retrieval failed") from exc
            if attempt:
                raise error
            delay = .3
            if retry_after:
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    try:
                        date = parsedate_to_datetime(retry_after)
                        if date.tzinfo is None:
                            raise ValueError
                        delay = (date - datetime.now(timezone.utc)).total_seconds()
                    except (TypeError, ValueError, OverflowError):
                        delay = .3
                if not math.isfinite(delay):
                    raise error
                delay = max(0, delay)
            # Long requested waits are not truncated into premature retries.
            if time.monotonic() + delay + .3 >= deadline:
                raise error
            if delay:
                time.sleep(delay)
        raise ProviderUnavailable("SEC retrieval failed")
    finally:
        _SEC_LOCK.release()


class FilingMonitor:
    def __init__(self, path=None):
        self.store = FactStore(path)
        self.financials = CompanyFinancials(path)
        self.theses = ThesisService(path)
        from quant_brain.core.filing_retrieval import RetrievalService
        from quant_brain.core.filing_sources import FilingSources
        self.retrieval = RetrievalService(path)
        self.sources = FilingSources(path)
        from quant_brain.core.filing_discovery import FilingDiscovery
        from quant_brain.core.company_universe import CompanyUniverse
        self.feeds = FilingDiscovery(path)
        self.universe = CompanyUniverse(path)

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

    def _import(self, owner, document, as_of, *, _retrieved=None, _read_only=False, _source_config=None,
                _processing=None, _feed_evidence=None):
        from quant_brain.core.filing_service import Document, load_document
        from quant_brain.core.filing_parser import PARSER_VERSION
        cutoff = _time(as_of)
        model = Document.model_validate(document)
        receipt = None
        if model.url:
            if not model.entity_id:
                raise ValueError("Monitored URL imports require an explicit entity_id")
            body, receipt = _retrieved or self.retrieval.retrieve(owner, model.entity_id, [model.url])
            parsed = load_document(model, _body=body, _retrieved_at=_time(receipt['retrieved_at']),_processing=_processing)
        else:
            parsed = load_document(model,_processing=_processing)
            body = base64.b64decode(model.content_base64, validate=True)
        snapshot = parsed.snapshot
        if snapshot.published_at and snapshot.published_at > cutoff:
            raise InsufficientEvidence("disclosure was not available by the cutoff")
        facts = [f for f in parsed.facts if f.available_at is not None and f.available_at <= cutoff
                 and f.period_end <= cutoff.date()]
        if not facts:
            raise InsufficientEvidence("no source facts available by cutoff")
        if _feed_evidence is not None:
            _source_config={**document,'expected_period_end':max(f.period_end for f in parsed.facts).isoformat()}
        if receipt is None:
            archive_id = self.retrieval.archive(owner, parsed.entity_id, body, model.source_url,
                                                origin="uploaded_filing")
            _, receipt = self.retrieval.read(owner, parsed.entity_id, archive_id)
            receipt = {**receipt, "stale": False, "network_verified": False}
        else:
            receipt = {**receipt, "network_verified": True}
        # An unchanged accession remains one import even if the containing live
        # companyfacts JSON changes when unrelated new filings are published.
        signature = sorted((_body({k: f.model_dump(mode="json")[k] for k in (
            "entity_id", "metric", "metric_definition", "value", "scale", "kind", "currency",
            "period_start", "period_end", "period_type", "fiscal_convention", "fiscal_year", "basis", "available_at")})) for f in facts)
        context={'parser_version':PARSER_VERSION,'pages':model.pages,'basis':model.basis,
                 'currency_hint':model.currency_hint,'acquisition':snapshot.provider,
                 'extraction_provenance':snapshot.rights_policy}
        key = _hash([parsed.entity_id, snapshot.document_id or snapshot.content_hash, signature, context])
        result = {"id": key, "entity_id": parsed.entity_id, "snapshot": snapshot.model_dump(mode="json"),
                  "parser": parsed.parser, "fact_ids": [f.id for f in facts], "created_at": _now(),
                  "warnings": list(parsed.warnings), "source_receipt": receipt,
                  "entity_name":parsed.entity_name,"market":parsed.market}
        if _processing is not None: result['preprocessing'] = _processing
        if _feed_evidence is not None: result['discovery_evidence'] = _feed_evidence
        with self.store._connection() as db:
            self._schema(db)
            if _source_config is not None:
                self.sources._schema(db)
            self.universe._schema(db)
            db.execute("BEGIN IMMEDIATE")
            if _source_config is not None:
                self.sources.guard_in(db, owner, parsed.entity_id, _source_config,
                                      hashlib.sha256(body).hexdigest(), read_only=_read_only)
            if not _read_only:
                self.universe.register_in(db,owner,parsed.entity_id,parsed.entity_name,parsed.market)
            old = db.execute("SELECT * FROM desk_imports WHERE owner=? AND id=?", (owner, key)).fetchone()
            if old:
                saved = json.loads(old["payload"])
                if _hash(saved) != old["checksum"]:
                    raise FactStoreError("invalid saved filing import")
                # The retained receipt binds the bytes that produced these fact
                # IDs. A later check of a changing companyfacts response is a
                # separate observation, not a replacement for that provenance.
                duplicate={**saved, "duplicate": True, "retrieval_check_receipt": receipt}
                if _processing is not None: duplicate['processing_observation']=_processing
                return duplicate
            if _read_only:
                raise InsufficientEvidence("Saved bytes have no accepted import for this accession, selection and cutoff; cached replay cannot create new facts")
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
            except (ValueError, FactContractError) as exc:
                failures.append({"index": index, "reason": str(exc)[:500]})
        if not imports:
            raise InsufficientEvidence("no supported facts extracted from supplied filings", {"failures": failures})
        updates = [update for entity in sorted({i["entity_id"] for i in imports})
                   for update in self._update_theses(owner, entity, as_of)]
        return {"imports": imports, "failures": failures, "updated_fact_ids": [fid for item in imports if not item["duplicate"] for fid in item["fact_ids"]],
                "thesis_updates": updates, "warnings": ["Extraction remains unverified; inspect source locations and coverage."]}

    def load_results_history(self, owner, entity_id, entity_name, as_of=None, max_documents=8, providers=None,
                             compare=False, _search=None, _fetch_feed=None):
        """Load past NSE results: recorded feed index first, then configured search, else ask the client."""
        from quant_brain.core import results_discovery as rd
        from quant_brain.core.nse_results_index import NSEResultsIndex
        owner = _text(owner, "owner")
        self._history_identity(entity_id, entity_name)
        if type(max_documents) is not int or not 1 <= max_documents <= 12:
            raise ValueError("max_documents must be 1-12")
        if type(compare) is not bool:
            raise ValueError("compare must be boolean")
        cutoff = as_of or datetime.now(timezone.utc).isoformat()
        _time(cutoff)
        sources, candidates = {}, {}
        index = NSEResultsIndex(self.store.path)
        try:
            sources["nse_feed_index"] = {"recorded": index.record(owner, _fetch=_fetch_feed)}
        except (ValueError, FactContractError, OSError) as exc:
            sources["nse_feed_index"] = {"recorded": None, "error": str(exc)[:200]}
        indexed = index.lookup(owner, entity_name)
        sources["nse_feed_index"]["matches"] = len(indexed)
        for row in indexed:
            candidates.setdefault(row["url"], {"url": row["url"], "filed_at": row["published_at"], "found_by": ["nse_feed_index"]})
        names = providers if (providers is not None or _search is not None) else rd.configured_providers()
        if names or _search is not None:
            found = rd.find_results_pages(entity_name, entity_id[3:], limit=max_documents, providers=names or None,
                                          compare=compare, search=_search)
            sources["search"] = {k: found[k] for k in ("queries", "providers", "coverage")}
            for item in found["candidates"]:
                existing = candidates.setdefault(item["url"], {**item, "found_by": []})
                existing["found_by"] = sorted(set(existing["found_by"]) | set(item["found_by"]))
        else:
            sources["search"] = {"providers": [], "note": "No search provider configured; see client_search."}
        ordered = sorted(candidates.values(), key=lambda c: c["filed_at"], reverse=True)[:max_documents]
        result = self._import_history(owner, entity_id, entity_name, [{"url": c["url"], "filed_at": c["filed_at"]} for c in ordered], cutoff)
        for item in result["imported"] + result["skipped"]:
            item["found_by"] = next((c["found_by"] for c in ordered if c["url"] == item["url"]), [])
        result["sources"] = sources
        if len(result["quarters_on_file"]) < 4:
            result["client_search"] = self._client_search(entity_id, entity_name)
        return result

    def import_results_pages(self, owner, entity_id, entity_name, pages, as_of=None):
        """Import NSE results documents whose links a client found (optionally with their bytes)."""
        from quant_brain.core.results_discovery import filed_at
        owner = _text(owner, "owner")
        self._history_identity(entity_id, entity_name)
        if not isinstance(pages, list) or not 1 <= len(pages) <= 12:
            raise ValueError("supply 1-12 pages")
        cutoff = as_of or datetime.now(timezone.utc).isoformat()
        _time(cutoff)
        items, rejected = [], []
        for page in pages:
            if not isinstance(page, dict) or set(page) - {"url", "content_base64"} or not isinstance(page.get("url"), str):
                raise ValueError("each page needs a url and optional content_base64")
            stamp = filed_at(page["url"])
            if stamp is None:
                rejected.append({"url": page["url"][:300], "reason": "not an official NSE Integrated Filing (Ind AS) results page or XBRL file"})
                continue
            items.append({"url": page["url"].strip(), "filed_at": stamp.isoformat(), "content_base64": page.get("content_base64")})
        result = self._import_history(owner, entity_id, entity_name, items, cutoff)
        result["skipped"] = rejected + result["skipped"]
        return result

    @staticmethod
    def _history_identity(entity_id, entity_name):
        if not isinstance(entity_id, str) or not re.fullmatch(r"IN:[A-Z0-9._&-]{1,80}", entity_id):
            raise ValueError("entity_id must be an Indian issuer identifier (IN:<NSE symbol>)")
        if not isinstance(entity_name, str) or not 3 <= len(entity_name.strip()) <= 200:
            raise ValueError("entity_name must contain 3 to 200 characters")

    def _import_history(self, owner, entity_id, entity_name, items, cutoff):
        imported, skipped = [], []
        for item in items:
            base = {"market": "IN", "entity_id": entity_id, "entity_name": entity_name, "available_at": item["filed_at"]}
            attempts = []
            # Prefer the server's own download of the official URL; client bytes are only a fallback
            # (and are labelled), so supplied bytes can never override what NSE actually serves.
            if not item.get("content_base64") or os.getenv("QUANT_EXCHANGE_FETCH_ENABLED") == "1":
                attempts.append({**base, "url": item["url"]})
            if item.get("content_base64"):
                attempts.append({**base, "content_base64": item["content_base64"], "source_url": item["url"]})
            result, reasons = None, []
            for document in attempts:
                try:
                    result = self._import(owner, document, cutoff)
                    used_bytes = "content_base64" in document
                    break
                except (ValueError, FactContractError) as exc:
                    reasons.append(str(exc)[:300])
            if result is None:
                skipped.append({"url": item["url"], "reason": " | ".join(reasons)[:600]})
                continue
            item = {**item, "content_base64": item.get("content_base64") if used_bytes else None}
            facts = [f for f in (self.store.get_fact(owner, fid) for fid in result["fact_ids"]) if f]
            imported.append({"url": item["url"], "filed_at": item["filed_at"], "duplicate": bool(result.get("duplicate")),
                             "supplied_by_client": bool(item.get("content_base64")),
                             "periods": sorted({f"{f.period_start}..{f.period_end} ({f.basis})" for f in facts}),
                             "fact_ids": result["fact_ids"]})
        # Count what is stored now (not only this call's documents), so repeated loads are stable,
        # but only filings that were public at the cutoff.
        limit = _time(cutoff)
        stored = {f"{f.period_start}..{f.period_end} ({f.basis})" for f in self.store.list_facts(owner, entity_id=entity_id)
                  if f.basis == "consolidated" and f.period_type == "duration" and f.metric in ("revenue", "net_income")
                  and f.available_at is not None and f.available_at <= limit}
        quarters = sorted(p for p in stored | {p for i in imported for p in i["periods"]} if p.endswith("(consolidated)") and
                          89 <= (datetime.fromisoformat(p[12:22]) - datetime.fromisoformat(p[:10])).days + 1 <= 92)
        updates = self._update_theses(owner, entity_id, cutoff) if any(not i["duplicate"] for i in imported) else []
        return {"entity_id": entity_id, "imported": imported, "skipped": skipped, "quarters_on_file": quarters,
                "thesis_updates": updates,
                "warnings": ["Missing quarters are not proof that no filing exists; search and feed coverage are bounded.",
                             "Extraction remains unverified; inspect source locations and coverage."]}

    @staticmethod
    def _client_search(entity_id, entity_name):
        from quant_brain.core.results_discovery import queries_for
        return {
            "instructions": ("Fewer than four consolidated quarters are on file. If you can search the web, look for this "
                             "company's NSE results pages with the queries below, then call nse_import_results_pages with the "
                             "official links. Only links matching accept_url_patterns are accepted; the server downloads and "
                             "verifies each one. If the server cannot download them, include each document's bytes as "
                             "content_base64."),
            "queries": queries_for(entity_name, entity_id[3:]),
            "accept_url_patterns": [
                "https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_<id>_<ddmmyyyyHHMMSS>_iXBRL_WEB.html",
                "https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_<id>_<ddmmyyyyHHMMSS>_WEB.xml",
            ],
            "next_tool": {"tool": "nse_import_results_pages", "entity_id": entity_id},
        }

    def configure_filing_sources(self, owner, entity_id, documents):
        return self.sources.configure(owner, entity_id, documents)

    def configure_filing_feed(self, owner, entity_id, entity_name, market, feed_url, basis=None, currency_hint=None,
                              feed_timezone=None, enabled=True):
        if type(enabled) is not bool: raise ValueError('enabled must be boolean')
        if not enabled: return {'removed':self.feeds.remove(owner,entity_id),'entity_id':entity_id}
        config=self.feeds.configure(owner,entity_id,entity_name,market,feed_url,basis,currency_hint,feed_timezone=feed_timezone)
        self.universe.register(owner,entity_id,entity_name,market)
        return {**config,'coverage':'configured_feed_only','warnings':['New report URLs can be discovered from this feed. Unsupported entries remain for review; feed coverage is not issuer-wide completeness.']}

    def list_filing_feeds(self, owner, entity_id=None):
        return {'feeds':self.feeds.list_feeds(owner,entity_id)}

    def discover_company_filings(self, owner, entity_id):
        return self.feeds.discover(owner,entity_id)

    def register_companies(self, owner, companies):
        return self.universe.register_many(owner,companies)

    def search_companies(self, owner, query='', limit=50, offset=0, as_of=None):
        return self.universe.search(owner,query,limit,offset,as_of)

    def lookup_listed_companies(self, owner, market, query='', limit=50, offset=0, refresh=False):
        return self.universe.lookup_listed_companies(owner,market,query,limit,offset,refresh)

    def screen_universe(self, owner, rules, as_of, query='', limit=25, offset=0):
        if type(limit) is not int or not 1<=limit<=25: raise ValueError('screen page limit must be 1-25')
        page=self.universe.search(owner,query,limit,offset,as_of)
        from quant_brain.core.research_analytics import ResearchAnalytics
        ids=[x['entity_id'] for x in page['issuers']]
        screen=ResearchAnalytics(self.store.path).screen_companies(owner,ids,rules,as_of) if ids else {'companies':[]}
        return {**screen,'status':'completed' if ids else 'no_companies','catalog':page,'warnings':list(screen.get('warnings',[]))+['Results cover this catalog page only, not the entire exchange. Follow next_offset to inspect more registered issuers.']}

    def get_filing_source_status(self, owner, entity_id):
        result=self.sources.status(owner, entity_id)
        result['feeds']=self.feeds.list_feeds(owner,entity_id)
        if result['feeds']: result['coverage']='configured_feed_and_documents' if not entity_id.startswith('US:') else 'SEC_recent_feed_and_documents'
        return result

    def get_filing_original(self, owner, entity_id, archive_id):
        """Read verified archive metadata; byte export is local to avoid oversized MCP replies."""
        try:
            body, metadata = self.retrieval.read(owner, entity_id, archive_id)
        except KeyError:
            raise InsufficientEvidence("Filing original not found") from None
        return {**metadata, "byte_count": len(body), "hash_verified": True,
                "warnings": ["Retained bytes establish what was parsed, not the accuracy of the issuer's accounts."]}

    def sync_company_filings(self, owner, entity_id, as_of=None, max_filings=8,
                             allow_cached=False, max_cache_age_hours=24):
        owner = _text(owner, "owner")
        live_refresh=as_of is None
        as_of=as_of or _now()
        _time(as_of)
        if not re.fullmatch(r"(?:US:[0-9]{10}|IN:[A-Z0-9_.&-]{1,80})", entity_id):
            raise ValueError("use US:10-digit-CIK or IN:issuer-ID")
        if type(max_filings) is not int or not 1 <= max_filings <= 12:
            raise ValueError("max_filings must be 1 to 12")
        if type(allow_cached) is not bool or type(max_cache_age_hours) is not int or not 1 <= max_cache_age_hours <= 8760:
            raise ValueError("allow_cached must be boolean and max_cache_age_hours from 1 to 8760")
        documents = self.sources.documents(owner, entity_id)
        deadline = time.monotonic() + 180
        attempts, imports, gaps = [], [], []
        feed_no_updates=False
        primary = None
        if entity_id.startswith("US:"):
            try:
                primary = self._sync_sec(owner, entity_id, as_of, max_filings)
                attempts.append({"provider": "SEC", "outcome": "live_checked"})
            except (FactContractError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                attempts.append({"provider": "local_storage" if getattr(exc,'code',None)=='archive_capacity_exceeded' else "SEC", "outcome": "unavailable",
                                 "code": getattr(exc, "code", "provider_unavailable")})
        if primary:
            imports.extend(primary['imports'])
            gaps.extend(primary['discovery']['gaps'])
        if self.feeds.configuration(owner,entity_id):
            try:
                discovery=self.feeds.discover(owner,entity_id,deadline=deadline)
                feed_no_updates=not discovery['candidates'] and not discovery['needs_review']
                feed_imports=0
                for candidate in discovery['candidates']:
                    if time.monotonic()>=deadline:
                        gaps.append({'provider':'feed','reason':'Sync deadline exceeded'})
                        break
                    if not live_refresh and _time(candidate['available_at'])>_time(as_of):
                        gaps.append({'url':candidate['url'],'reason':'Feed observation was first known after the requested cutoff'})
                        continue
                    document={k:candidate[k] for k in ('market','entity_id','entity_name','available_at','url','basis','currency_hint') if candidate.get(k) is not None}
                    try:
                        fetched=self.retrieval.retrieve(owner,entity_id,[candidate['url']],deadline=deadline)
                        _, original=self.retrieval.read(owner,entity_id,fetched[1]['archive_id'])
                        first_content=_time(original['first_retrieved_at'])
                        document['available_at']=max(_time(candidate['available_at']),first_content).isoformat()
                        if live_refresh: as_of=_now()
                        if _time(document['available_at'])>_time(as_of):
                            raise InsufficientEvidence('Discovered source content was first observed after the cutoff')
                        evidence={k:candidate[k] for k in ('source_feed','published_at','first_seen_at','publication_proof')}
                        item=self._import(owner,document,as_of,_retrieved=fetched,_feed_evidence=evidence)
                        imports.append(item); feed_imports+=1
                    except (FactContractError,ValueError,KeyError,TypeError,ArchiveCapacityError) as exc:
                        gaps.append({'url':candidate['url'],'reason':'Discovered report requires review or is unsupported','code':getattr(exc,'code','invalid_document')})
                gaps.extend({'url':c['url'],'reason':c['reason']} for c in discovery['needs_review'])
                attempts.append({'provider':'feed','outcome':'live_checked' if feed_imports else 'checked_no_updates' if feed_no_updates else 'review_required',
                                 'feed_url':discovery['feed_url'],'candidates':len(discovery['candidates']),
                                 'needs_review':len(discovery['needs_review']),'truncated':discovery['truncated']})
            except (FactContractError,ValueError,KeyError,TypeError,TimeoutError,ArchiveCapacityError) as exc:
                attempts.append({'provider':'local_storage' if isinstance(exc,ArchiveCapacityError) else 'feed','outcome':'unavailable', 'code':getattr(exc,'code','feed_unavailable')})
                gaps.append({'provider':'feed','reason':'Configured feed discovery failed; previous evidence was retained'})
        # Independent configured documents are all evaluated. A successful HTTP
        # response containing an error page or wrong issuer cannot stop fallback.
        for doc in documents:
            if time.monotonic() >= deadline:
                gaps.append({"url": doc['url'], "reason": "sync deadline exceeded"})
                break
            try:
                fetched = self.retrieval.retrieve(owner, entity_id, [doc['url']],
                    allow_stale=allow_cached, max_age_hours=max_cache_age_hours, deadline=deadline)
                item = self._import(owner, doc, as_of, _retrieved=fetched, _read_only=fetched[1]['stale'], _source_config=doc)
                imports.append(item)
                attempts.append({"url": doc['url'], "outcome": "cached_only" if fetched[1]['stale'] else "live_checked",
                                 "retrieval": fetched[1]})
            except (FactContractError, ValueError, KeyError, TypeError, ArchiveCapacityError) as exc:
                attempts.append({"url": doc['url'], "outcome": "failed", "code": getattr(exc, "code", "invalid_document"),
                                 "retrieval_attempts": getattr(exc, "attempts", [])})
                gaps.append({"url": doc['url'], "reason": "Document unavailable, unsupported or identity/period evidence insufficient"})
        live_imports = [i for i in imports if not i.get('retrieval_check_receipt', i.get('source_receipt', {})).get('stale')]
        cached_imports = [i for i in imports if i.get('retrieval_check_receipt', i.get('source_receipt', {})).get('stale')]
        status = "partial" if live_imports and (gaps or any(a['outcome'] in {'unavailable', 'failed', 'cached_only'} for a in attempts)) else "live_checked" if live_imports else "cached_only" if cached_imports else "failed"
        if not imports and feed_no_updates:
            status='partial' if gaps or any(a['outcome'] in {'unavailable','failed'} for a in attempts) else 'checked_no_updates'
        check = {"entity_id": entity_id, "checked_at": _now(), "status": status, "attempts": attempts,
                 "gaps": gaps, "as_of":as_of,"coverage": "SEC_recent_and_configured_documents" if entity_id.startswith('US:') else "configured_documents_only"}
        if self.feeds.configuration(owner,entity_id):
            check['coverage']='SEC_recent_feed_and_documents' if entity_id.startswith('US:') else 'configured_feed_and_documents'
        self.sources.record(owner, entity_id, check)
        if not imports and not feed_no_updates:
            if any(a.get('code')=='archive_capacity_exceeded' for a in attempts+gaps):
                raise ArchiveCapacityError('Local archive capacity exceeded; source access was not diagnosed as an outage. Back up and review retained storage.')
            raise ProviderUnavailable("No supported live filing could be ingested. Inspect get_filing_source_status; configure reviewed issuer links or upload a report. Existing evidence was retained.")
        # Cached replay cannot certify a new filing check or trigger a new thesis
        # checkpoint. Existing cached imports remain readable during an outage.
        updates = self._update_theses(owner, entity_id, as_of) if live_imports else []
        warnings = ["Discovery covers only the configured bounded feed window, not the issuer's full archive." if self.feeds.configuration(owner,entity_id) else "Configured links cover only those documents; new report URLs are not discovered automatically.",
                    "Check reported periods separately from retrieval time; source extraction remains unverified."]
        if status in {'partial','cached_only'}:
            warnings.append("Source coverage is degraded; a successful download does not mean every route is available.")
        if cached_imports:
            warnings.append("Saved copies were used during a live retrieval failure. Their original verification times were preserved.")
        if feed_no_updates:
            warnings.append('The feed returned no matching report in its current window. '+('No facts or thesis checkpoints were changed. ' if not imports else 'Other configured documents were processed separately. ')+'This does not prove no other disclosure exists.')
        return {"imports": imports, "updated_fact_ids": [fid for i in live_imports if not i['duplicate'] for fid in i['fact_ids']],
                "thesis_updates": updates, "source_check": check,
                "discovery": {**(primary['discovery'] if primary else {"provider": "configured_sources", "entity_id": entity_id, "selected_accessions": []}),
                              "status": status, "gaps": gaps, "attempts": attempts}, "warnings": warnings}

    def _sync_sec(self, owner, entity_id, as_of, max_filings=8):
        owner = _text(owner, "owner")
        cutoff = _time(as_of)
        if not re.fullmatch(r"US:[0-9]{10}", entity_id):
            raise ValueError("automatic discovery currently supports US:10-digit-CIK issuers; ingest supported documents for other issuers")
        if type(max_filings) is not int or not 1 <= max_filings <= 12:
            raise ValueError("max_filings must be 1 to 12")
        deadline = time.monotonic() + 180
        cik = entity_id[3:]
        metadata_body = _sec_get(f"/submissions/CIK{cik}.json")
        metadata = json.loads(metadata_body)
        if f"{int(metadata['cik']):010}" != cik:
            raise InsufficientEvidence("SEC issuer identity mismatch")
        recent = metadata.get("filings", {}).get("recent", {})
        selected = []
        primary_documents={}
        for index,(form, accession, filed) in enumerate(zip(recent.get("form", []), recent.get("accessionNumber", []), recent.get("filingDate", []))):
            if form not in {"10-K", "10-K/A", "10-Q", "10-Q/A"}:
                continue
            available = datetime.combine(datetime.fromisoformat(filed).date() + timedelta(days=1),
                                         datetime.min.time(), ZoneInfo("America/New_York")).astimezone(timezone.utc)
            if available <= cutoff and re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession):
                selected.append((filed, accession))
                filenames=recent.get('primaryDocument',[])
                filename=filenames[index] if isinstance(filenames,list) and index<len(filenames) else None
                if isinstance(filename,str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,180}\.(?:htm|html|xml|pdf)',filename,re.I) and '..' not in filename:
                    primary_documents[accession]={'accession':accession,'form':form,'filing_date':filed,
                        'url':f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-','')}/{filename}"}
        selected = sorted(set(selected), reverse=True)[:max_filings]
        if not selected:
            raise InsufficientEvidence("no eligible recent filings by cutoff; older submissions files are not automatically backfilled")
        if time.monotonic() >= deadline: raise ProviderUnavailable("filing sync deadline exceeded")
        body = _sec_get(f"/api/xbrl/companyfacts/CIK{cik}.json")
        company = json.loads(body)
        if f"{int(company['cik']):010}" != cik:
            raise InsufficientEvidence("SEC financial-data identity mismatch")
        # Submissions change for unrelated forms (e.g. Form 4). Do not retain a
        # new large immutable copy on every poll: only imported financial-source
        # bodies need the original-byte archive; selected accessions are reported.
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        archive_id = self.retrieval.archive(owner, entity_id, body, url)
        _, receipt = self.retrieval.read(owner, entity_id, archive_id)
        receipt.update(stale=False, network_verified=True, attempts=[{"url": url, "outcome": "success"}])
        imports, gaps = [], []
        for _, accession in reversed(selected):
            if time.monotonic() >= deadline:
                gaps.append({"accession": accession, "reason": "Sync deadline exceeded; earlier imports were retained"})
                break
            doc = {"market": "US", "entity_id": entity_id, "entity_name": company["entityName"],
                   "accession": accession, "url": url}
            try:
                imports.append(self._import(owner, doc, as_of, _retrieved=(body, receipt)))
            except (FactContractError, ValueError, FactStoreError):
                gaps.append({"accession": accession, "reason": "Supported source-bound facts unavailable; no values guessed"})
        if not imports:
            raise InsufficientEvidence("no supported facts extracted from discovered filings")
        return {"imports": imports, "updated_fact_ids": [fid for item in imports if not item["duplicate"] for fid in item["fact_ids"]],
                "thesis_updates": [],
                "discovery": {"provider": "SEC", "entity_id": entity_id, "selected_accessions": [a for _, a in selected],
                              "primary_documents":[primary_documents[a] for _,a in selected if a in primary_documents],
                              "gaps": gaps, "fetched_at": _now()},
                "warnings": ["Recent submissions only; coverage is bounded. Filed-date availability is conservative, not intraday."]}

    def watch_company_filings(self, owner, entity_id, thesis_id, interval_minutes=60):
        owner = _text(owner, "owner")
        state = self.theses.get_thesis(owner, thesis_id)
        if state["thesis"]["entity_id"] != entity_id or not re.fullmatch(r"(?:US:[0-9]{10}|IN:[A-Z0-9_.&-]{1,80})", entity_id):
            raise ValueError("watch must match an owned US or Indian issuer thesis")
        if entity_id.startswith('IN:') and not self.sources.documents(owner, entity_id) and not self.feeds.configuration(owner,entity_id):
            raise ValueError("Indian issuer watches require configured official report links or a discovery feed")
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

    def poll_filing_watches(self, owner, as_of=None):
        owner = _text(owner, "owner")
        if as_of is not None: _time(as_of)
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
                    source_status = update.get('discovery', {}).get('status', 'live_checked')
                    result = {'watch_id': row['id'], 'status': 'checked' if source_status in {'live_checked','checked_no_updates'} else 'degraded', 'checked_at': _now(), 'new_fact_count': len(update['updated_fact_ids']), 'thesis_updates': update['thesis_updates'], 'discovery': update['discovery']}
                except Exception as exc:
                    result = {'watch_id': row['id'], 'status': 'failed', 'checked_at': _now(), 'code':getattr(exc,'code','filing_check_failed'), 'error': 'Filing check did not complete. Existing evidence was retained; inspect source status for any completed imports.'}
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
