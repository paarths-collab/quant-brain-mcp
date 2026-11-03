"""Common market response and deterministic issuer/listing operations."""
from __future__ import annotations

from datetime import datetime, timezone
import re

from quant_brain.core.market_identity import ListingStore
from quant_brain.core.fact_store import FactStore


class StaleListing(ValueError):
    code = "stale_evidence"


def envelope(market, result=None, status="complete", error=None, unknowns=None,
             next_actions=None, evidence=None, assumptions=None):
    return {"schema_version": "1.0", "market": market, "status": status,
            "result": result, "evidence": evidence or [], "assumptions": assumptions or [],
            "unknowns": unknowns or [], "next_actions": next_actions or [], "error": error}


class BaseMarketAdapter:
    market: str

    def __init__(self, path=None):
        self.path = FactStore(path).path
        self.listings = ListingStore(self.path)

    def failure(self, code, message, *, retryable=False, status="unavailable", next_actions=None):
        return envelope(self.market, status=status,
                        error={"code": code, "message": message, "retryable": retryable},
                        unknowns=[message], next_actions=next_actions)

    def local_search(self, owner, query="", limit=50, offset=0):
        result = self.listings.search(owner, self.market, query, limit, offset)
        result.update(coverage="local_catalog_only", directory_status="local", network_used=False)
        return envelope(self.market, result, unknowns=["Local catalog coverage is not the exchange universe; user-supplied identities are unverified."],
                        next_actions=[{"tool": "register_listings"}] if not result["listings"] else [])

    def local_resolve(self, owner, query, exchange=None):
        result = self.listings.search(owner, self.market, query, limit=100)
        candidates = []
        while True:
            candidates.extend(x for x in result["listings"] if (not exchange or x["exchange"] == exchange)
                              and query.upper() in {x["listing_id"], x["entity_id"], x["symbol"]})
            if result["next_offset"] is None:
                break
            result = self.listings.search(owner, self.market, query, limit=100, offset=result["next_offset"])
        if len(candidates) == 1:
            return envelope(self.market, {"listing": candidates[0], "coverage": "local_catalog_only", "network_used": False},
                            status="partial", unknowns=["Stored identity returned without external revalidation; user assertions are not provider verification."],
                            next_actions=[{"tool": self.market.lower() + "_get_readiness"}])
        if candidates:
            return envelope(self.market, {"candidates": candidates}, status="ambiguous",
                            error={"code": "ambiguous_identity", "message": "Select an exact listing ID", "retryable": False})
        return self.failure("unresolved_identity", "No exact local listing. Register a user-supplied listing, or explicitly enable an optional provider.",
                            next_actions=[{"tool": "register_listings"}])

    def _listing(self, owner, listing_id):
        allowed = ("NSE:",) if self.market == "NSE" else ("NYSE:", "NASDAQ:")
        if not isinstance(listing_id, str) or not listing_id.startswith(allowed):
            raise ValueError("Listing is outside this tool's market")
        item = self.listings.get(owner, listing_id)
        if item is None:
            raise ValueError("Resolve the listing with this market's resolve_company tool first")
        if item.get("identity_basis") == "user_supplied":
            raise ValueError("Local user-supplied identity is unverified for prices; enable yfinance and resolve with refresh=True before market-data retrieval")
        if item["market"] != self.market:
            raise ValueError("Stored listing does not match this market")
        if item.get("identity_status") != "resolved" or item.get("security_type") != "EQUITY":
            raise ValueError("Listing security identity has not been resolved")
        try:
            confirmed = datetime.fromisoformat(item["retrieved_at"].replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - confirmed).total_seconds()
            if not 0 <= age <= 86400:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise StaleListing("Listing confirmation is missing, future or older than 24 hours; resolve_company before price retrieval") from None
        return item

    def _entity(self, owner, entity_id):
        pattern = r"IN:[A-Z0-9._&-]{1,80}" if self.market == "NSE" else r"US:[0-9]{10}"
        if not isinstance(entity_id, str) or not re.fullmatch(pattern, entity_id):
            raise ValueError("Issuer is outside this tool's market")
        # A country prefix alone does not prove a supported exchange listing.
        found = self.listings.search(owner, self.market, entity_id, limit=100)["listings"]
        if not any(item["entity_id"] == entity_id for item in found):
            raise ValueError("Resolve a supported listing for this issuer before using the market tools")

    def quote(self, owner, listing_id):
        from quant_brain.tools.trading.quotes import get_quotes
        from quant_brain.core.optional_yahoo import require_enabled
        require_enabled()
        listing = self._listing(owner, listing_id)
        symbol = listing["provider_symbols"]["yahoo"]
        result = get_quotes([symbol])
        quote = result.get("quotes", {}).get(symbol)
        if not quote or quote.get("error"):
            return self.failure("provider_unavailable", "Quote provider did not return a usable observation", retryable=True)
        aliases = {"NSE": {"NSE", "NSI"}, "NYSE": {"NYSE", "NYQ"},
                   "NASDAQ": {"NASDAQ", "NMS", "NGM", "NCM", "NAS", "NASDAQGS", "NASDAQGM", "NASDAQCM"}}
        observed_exchange = str(quote.get("exchange") or "").upper()
        if observed_exchange not in aliases[listing["exchange"]]:
            return self.failure("listing_mismatch", "Quote exchange is missing or differs from the resolved listing")
        result["listing"] = listing
        result["provider"] = "yahoo"
        return envelope(self.market, result, status="partial" if result.get("freshness_status") != "fresh" else "complete",
                        unknowns=["Quote observation freshness is unknown"] if result.get("freshness_status") != "fresh" else [],
                        evidence=[{"provider": "yahoo", "symbol": symbol, "listing_id": listing_id,
                                   "fetched_at": result.get("fetched_at"), "market_timestamp": result.get("market_timestamp")}])

    def history(self, owner, listing_id, period="1y"):
        from quant_brain.core.data_loader import fetch_stock_data
        from quant_brain.core.optional_yahoo import require_enabled
        require_enabled()
        listing = self._listing(owner, listing_id)
        symbol = listing["provider_symbols"]["yahoo"]
        frame = fetch_stock_data(symbol, period=period)
        if isinstance(frame, dict) or frame is None or frame.empty:
            return self.failure("provider_unavailable", "Price history is unavailable", retryable=True)
        # Daily history carries session dates, not verified live observation timestamps.
        import json
        import pandas as pd
        prices = frame.loc[:, [x for x in ("Open", "High", "Low", "Close", "Volume") if x in frame]]
        if isinstance(prices.columns, pd.MultiIndex):
            return self.failure("provider_shape", "Price history contains unexpected multiple securities")
        rows = json.loads(prices.tail(2500).to_json(orient="table", date_format="iso"))["data"]
        retrieved = datetime.now(timezone.utc).isoformat()
        result = {"listing": listing, "provider": "yahoo", "period": period, "rows": rows,
                  "adjustment": "provider dividend/split adjusted OHLC", "currency": listing.get("currency"),
                  "retrieved_at": retrieved, "total_rows": len(prices), "truncated": len(prices) > 2500,
                  "coverage": "returned sessions only; exchange-calendar completeness not established"}
        return envelope(self.market, result, status="partial" if len(prices) > 2500 else "complete",
                        evidence=[{"provider": "yahoo", "symbol": symbol, "listing_id": listing_id,
                                   "retrieved_at": retrieved}],
                        unknowns=["History currency not supplied by listing source"] if not listing.get("currency") else [])

    def discover(self, owner, entity_id):
        from quant_brain.core.filing_discovery import FilingDiscovery
        self._entity(owner, entity_id)
        service = FilingDiscovery(self.path)
        if not service.list_feeds(owner, entity_id):
            return self.failure("configuration_required", "No reviewed disclosure feed is configured for this issuer",
                                next_actions=[{"tool": "configure_filing_feed", "entity_id": entity_id}])
        result = service.discover(owner, entity_id)
        return envelope(self.market, result, assumptions=["Discovery covers the configured reviewed feed only"])

    def sync(self, owner, entity_id, as_of=None, max_filings=8):
        from quant_brain.core.filing_monitor import FilingMonitor
        self._entity(owner, entity_id)
        result = FilingMonitor(self.path).sync_company_filings(owner, entity_id, as_of=as_of, max_filings=max_filings)
        discovery = result.get("discovery", {})
        degraded = discovery.get("status") in {"partial", "cached_only", "unavailable"} or bool(discovery.get("gaps"))
        usable = bool(result.get("imports"))
        status = ("partial" if usable else "unavailable") if degraded else "complete"
        return envelope(self.market, result, status=status, unknowns=discovery.get("gaps", []),
                        assumptions=["Synchronization uses permitted configured sources or supported SEC discovery; coverage is bounded"])

    def _registered_name(self, owner, entity_id):
        self._entity(owner, entity_id)
        names = {item["name"] for item in self.listings.search(owner, self.market, entity_id, limit=100)["listings"]
                 if item["entity_id"] == entity_id and item.get("name")}
        if len(names) != 1:
            raise ValueError("Register exactly one listing name for this issuer before loading history")
        return names.pop()

    def _history_envelope(self, result):
        status = "complete" if len(result["quarters_on_file"]) >= 4 else ("partial" if result["imported"] else "unavailable")
        unknowns = [] if result["imported"] else ["No matching NSE results document was imported"]
        next_actions = [result["client_search"]["next_tool"]] if result.get("client_search") else []
        return envelope(self.market, result, status=status, unknowns=unknowns, next_actions=next_actions,
                        assumptions=["Each document's company name and NSE symbol are checked before import"])

    def results_history(self, owner, entity_id, as_of=None, max_documents=8, providers=None, compare=False):
        from quant_brain.core.filing_monitor import FilingMonitor
        if self.market != "NSE":
            raise ValueError("Results history supports NSE issuers only")
        name = self._registered_name(owner, entity_id)
        return self._history_envelope(FilingMonitor(self.path).load_results_history(
            owner, entity_id, name, as_of=as_of, max_documents=max_documents, providers=providers, compare=compare))

    def import_results_pages(self, owner, entity_id, pages, as_of=None):
        from quant_brain.core.filing_monitor import FilingMonitor
        if self.market != "NSE":
            raise ValueError("Results history supports NSE issuers only")
        name = self._registered_name(owner, entity_id)
        return self._history_envelope(FilingMonitor(self.path).import_results_pages(owner, entity_id, name, pages, as_of=as_of))

    def financials(self, owner, entity_id, as_of, basis="consolidated", currency=None):
        from quant_brain.core.company_financials import CompanyFinancials
        self._entity(owner, entity_id)
        result = CompanyFinancials(self.path).get_company_financials(owner, entity_id, as_of, basis, currency)
        return envelope(self.market, result, status="complete" if result["rows"] else "unavailable",
                        unknowns=[] if result["rows"] else ["No eligible stored financial facts for the requested scope"],
                        next_actions=[] if result["rows"] else [{"tool": self.market.lower() + "_sync_company_filings", "entity_id": entity_id}])

    def peers(self, owner, entity_ids, metrics, as_of, period="annual", basis="consolidated", currency=None):
        from quant_brain.core.research_analytics import ResearchAnalytics
        if not isinstance(entity_ids, list) or not 1 <= len(entity_ids) <= 25:
            raise ValueError("Supply 1–25 issuer IDs")
        for entity in entity_ids:
            self._entity(owner, entity)
        result = ResearchAnalytics(self.path).compare_peers(owner, entity_ids, metrics, as_of, period, basis, currency)
        missing = [row["entity_id"] for row in result["rows"] if any(m.get("status") != "available" for m in row["metrics"])]
        incompatible = [warning for warning in result.get("warnings", [])
                        if warning.startswith(("Periods differ", "Currencies differ", "Metric definitions differ"))]
        usable = any(m.get("status") == "available" for row in result["rows"] for m in row["metrics"])
        status = "unavailable" if not usable else "partial" if missing or incompatible else "complete"
        return envelope(self.market, result, status=status,
                        unknowns=[f"Missing or incompatible inputs for {entity}" for entity in missing] + incompatible)

    def readiness(self, owner, entity_id, operation, metrics, as_of, period="annual", basis="consolidated", currency=None):
        from quant_brain.core.readiness import task_readiness
        self._entity(owner, entity_id)
        result = task_readiness(self.path, owner, entity_id, operation, metrics, as_of, period, basis, currency)
        return envelope(self.market, result, status="complete" if result["ready"] else "partial" if result["usable"] else "unavailable",
                        unknowns=result["missing"], next_actions=result["next_actions"])
