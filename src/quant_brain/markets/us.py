"""Bounded NYSE/Nasdaq discovery and corroborated company-equity identity.

SEC's exchange directory identifies issuers and listing candidates, not asset
classes. Search never promotes those candidates to tradable company equities.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timezone
import json
import re
import time

from quant_brain.core.filing_fetch import FilingAuthError, FilingRateLimit
from quant_brain.core.filing_retrieval import RetrievalService
from quant_brain.core.financial_facts import ProviderAuthFailed, ProviderRateLimited, ProviderUnavailable
from quant_brain.core.source_permissions import SourcePermissionRequired, check_fetch_permission
from quant_brain.markets.base import BaseMarketAdapter, envelope

DIRECTORY_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
DIRECTORY_ENTITY = "DIRECTORY:US:EXCHANGES"
MAX_DIRECTORY_BYTES = 10 * 1024 * 1024
CACHE_SECONDS = 24 * 3600
_EXCHANGES = {"NYSE", "NASDAQ"}
_YAHOO_EXCHANGES = {
    "NYSE": {"NYSE", "NYQ"},
    "NASDAQ": {"NASDAQ", "NMS", "NGM", "NCM", "NAS", "NASDAQGS", "NASDAQGM", "NASDAQCM"},
}
_FOREIGN_SUFFIXES = {"NS", "BO", "L", "TO", "V", "AX", "HK", "T", "PA", "DE", "F", "SW", "SI", "KS", "KQ", "SS", "SZ", "NZ", "SA", "MX", "TA", "AS", "MI", "MC", "ST", "OL", "CO", "HE", "IR", "BR", "LS", "VI", "WA", "JK", "KL", "BK", "TW", "TWO"}


def _now():
    return datetime.now(timezone.utc)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate SEC directory key")
        result[key] = value
    return result


def _parse_directory(body):
    """Decode the exchange-bearing SEC layout without collapsing issuer listings."""
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_DIRECTORY_BYTES:
        raise ValueError("Invalid SEC directory size")
    try:
        raw = json.loads(body.decode("utf-8-sig"), object_pairs_hook=_unique_pairs)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Malformed SEC exchange directory") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("fields"), list) or not isinstance(raw.get("data"), list):
        raise ValueError("SEC exchange directory requires fields and data")
    fields = raw["fields"]
    if any(not isinstance(x, str) for x in fields) or len(set(fields)) != len(fields) or not {"cik", "name", "ticker", "exchange"} <= set(fields):
        raise ValueError("Unsupported SEC exchange directory fields")
    if not 1 <= len(raw["data"]) <= 50000:
        raise ValueError("Unsupported SEC directory row count")
    records, identities = [], set()
    for values in raw["data"]:
        if not isinstance(values, list) or len(values) != len(fields):
            raise ValueError("Invalid SEC directory row")
        row = dict(zip(fields, values))
        cik, name, symbol, exchange = (row[k] for k in ("cik", "name", "ticker", "exchange"))
        if type(cik) is not int or not 1 <= cik <= 9999999999:
            raise ValueError("Invalid SEC CIK")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 500:
            raise ValueError("Invalid SEC issuer name")
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9.&-]{0,39}", symbol):
            raise ValueError("Invalid SEC ticker")
        if exchange is not None and (not isinstance(exchange, str) or not 1 <= len(exchange) <= 50):
            raise ValueError("Invalid SEC exchange")
        exchange = exchange.upper() if exchange else None
        identity = (exchange, symbol)
        if identity in identities:
            raise ValueError("Duplicate or conflicting SEC listing")
        identities.add(identity)
        share_class = row.get("share_class")
        if share_class is not None and (not isinstance(share_class, str) or len(share_class) > 100):
            raise ValueError("Invalid supplied share class")
        records.append({"schema_version": "1.0", "entity_id": f"US:{cik:010}",
                        "listing_id": f"{exchange}:{symbol}" if exchange else None,
                        "market": "US", "country": "US", "exchange": exchange,
                        "symbol": symbol, "name": name.strip(), "security_id": None,
                        "share_class": share_class, "security_type": None,
                        "identity_status": "unresolved", "provider_symbols": {"sec": symbol},
                        "currency": None, "source_url": DIRECTORY_URL})
    return sorted(records, key=lambda x: (x["exchange"] or "", x["symbol"], x["entity_id"]))


def _error(exc):
    if getattr(exc, "code", None) in {"provider_disabled", "provider_not_installed"}:
        return exc.code, str(exc), False
    if isinstance(exc, SourcePermissionRequired):
        return "permission_denied", str(exc), False
    if isinstance(exc, (FilingRateLimit, ProviderRateLimited)):
        return "provider_rate_limited", "Provider rate limit reached; retry later", True
    if isinstance(exc, FilingAuthError):
        return "provider_auth_failed", "SEC directory access was denied", False
    if isinstance(exc, ProviderAuthFailed):
        return "provider_auth_failed", str(exc), False
    if isinstance(exc, ValueError) and "QUANT_SEC_USER_AGENT" in str(exc):
        return "configuration_required", "Configure QUANT_SEC_USER_AGENT with an application name and public contact", False
    # yfinance has its own error classes; do not retry through another provider.
    if type(exc).__name__ == "YFRateLimitError":
        return "provider_rate_limited", "Yahoo rate limit reached; retry later", True
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 429:
        return "provider_rate_limited", "Provider rate limit reached; retry later", True
    if status in (401, 403):
        return "provider_auth_failed", "Provider denied metadata access", False
    if isinstance(exc, ValueError):
        return "provider_unavailable", "Provider returned an invalid directory or metadata response", True
    return "provider_unavailable", "Provider is unavailable; retry later", True


def _yahoo_metadata(symbol):
    """One exact-symbol probe, with no punctuation or cross-market retry."""
    from quant_brain.core.optional_yahoo import yf
    check_fetch_permission("https://query1.finance.yahoo.com/v10/finance/quoteSummary/" + symbol)
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        info = None
        try:
            info = executor.submit(yf.Ticker(symbol).get_info).result(timeout=20)
        except FutureTimeout as exc:
            raise ProviderUnavailable("Yahoo metadata request timed out") from exc
        except Exception:
            info = None
        if isinstance(info, dict) and info.get("symbol"):
            return info
        # Yahoo often withholds the full profile from cloud hosts. Its quote
        # metadata still states the exact symbol's exchange, type and currency.
        return executor.submit(_yahoo_quote_metadata, symbol).result(timeout=20)
    except FutureTimeout as exc:
        raise ProviderUnavailable("Yahoo metadata request timed out") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _yahoo_quote_metadata(symbol):
    """Exchange, quote type and currency for the exact symbol from Yahoo's quote metadata."""
    from quant_brain.core.optional_yahoo import yf
    fast = yf.Ticker(symbol).fast_info
    read = (lambda key: fast.get(key)) if hasattr(fast, "get") else (lambda key: getattr(fast, key, None))
    exchange, quote_type, currency = read("exchange"), read("quoteType"), read("currency")
    if not exchange or not quote_type:
        return {}
    return {"symbol": symbol, "exchange": exchange, "quoteType": quote_type, "currency": currency,
            "metadata_source": "yahoo_quote_metadata"}


class USAdapter(BaseMarketAdapter):
    market = "US"

    def _validate_query(self, query, *, allow_empty=False):
        if not isinstance(query, str) or len(query) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in query):
            return self.failure("invalid_input", "Supply a query of at most 200 characters", status="error")
        query = query.strip().upper()
        if not query and not allow_empty:
            return self.failure("invalid_input", "Supply a US ticker, listing ID or issuer ID", status="error")
        if re.search(r"\.(?:" + "|".join(_FOREIGN_SUFFIXES) + r")$", query) or query.startswith(("NSE:", "IN:", "BSE:")):
            return self.failure("wrong_market", "This tool accepts supported NYSE/Nasdaq company listings only", status="unsupported")
        if ":" in query:
            prefix = query.split(":", 1)[0]
            if prefix not in _EXCHANGES | {"US"}:
                return self.failure("unsupported_exchange", "Only NYSE and Nasdaq listings are supported", status="unsupported")
            if prefix == "US" and not re.fullmatch(r"US:[0-9]{10}", query):
                return self.failure("invalid_input", "US issuer IDs require a ten-digit CIK", status="error")
        if any(token in query for token in ("=", "^", "/")) or re.fullmatch(r"[A-Z0-9]+-(USD|USDT|EUR|BTC|ETH)", query):
            return self.failure("unsupported_asset_class", "Only confirmed NYSE/Nasdaq company equities are supported", status="unsupported")
        return None

    def _directory(self, owner, refresh=False):
        """Return validated rows, immutable receipt, cache state and refresh failure."""
        self.listings._owner(owner)
        archive = RetrievalService(self.path)
        with archive.store._connection() as db:
            archive._schema(db)
            prior = db.execute("""SELECT id FROM filing_originals_v2
                WHERE owner=? AND entity_id=? AND source_url=? AND source_kind='official_filing'
                ORDER BY retrieved_at DESC,id DESC LIMIT 1""", (owner, DIRECTORY_ENTITY, DIRECTORY_URL)).fetchone()
        cached = archive.read(owner, DIRECTORY_ENTITY, prior["id"]) if prior else None
        if cached:
            age = (_now() - datetime.fromisoformat(cached[1]["retrieved_at"])).total_seconds()
            if not refresh and 0 <= age <= CACHE_SECONDS:
                return _parse_directory(cached[0]), cached[1], "cached", None
        try:
            from quant_brain.core.filing_fetch import fetch_filing_result
            body, final_url = fetch_filing_result(DIRECTORY_URL, deadline=time.monotonic() + 40,
                                                 max_bytes=MAX_DIRECTORY_BYTES)
            rows = _parse_directory(body)  # A denial/error page must never replace a good archive.
            archive_id = archive.archive(owner, DIRECTORY_ENTITY, body, source_url=DIRECTORY_URL,
                                         retrieved_at=_now().isoformat(), final_url=final_url)
            _, receipt = archive.read(owner, DIRECTORY_ENTITY, archive_id)
            return rows, receipt, "live_checked", None
        except (ProviderUnavailable, ProviderAuthFailed, ProviderRateLimited, ValueError, TimeoutError, OSError) as exc:
            if cached:
                return _parse_directory(cached[0]), cached[1], "cached_only", _error(exc)
            raise

    def search(self, owner, query="", limit=50, offset=0, refresh=False):
        self.listings._owner(owner)
        invalid = self._validate_query(query, allow_empty=True)
        if invalid:
            return invalid
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 50000 or type(refresh) is not bool:
            return self.failure("invalid_input", "limit must be 1–100, offset 0–50000, and refresh boolean", status="error")
        import os
        if not refresh and not os.getenv("QUANT_SEC_USER_AGENT", "").strip():
            return self.local_search(owner, query, limit, offset)
        try:
            rows, receipt, state, failure = self._directory(owner, refresh)
        except (ProviderUnavailable, ProviderAuthFailed, ProviderRateLimited, ValueError, TimeoutError, OSError) as exc:
            code, message, retryable = _error(exc)
            return self.failure(code, message, retryable=retryable)
        needle = query.strip().casefold()
        supported = [r for r in rows if r["exchange"] in _EXCHANGES]
        matching = [r for r in supported if needle in (r["symbol"] + " " + r["listing_id"] + " " + r["name"] + " " + r["entity_id"]).casefold()]
        age = (_now() - datetime.fromisoformat(receipt["retrieved_at"])).total_seconds()
        items = [{**r, "retrieved_at": receipt["retrieved_at"]} for r in matching[offset:offset + limit]]
        source = {**receipt, "provider": "sec", "cache_age_seconds": age,
                  "freshness_status": "fresh" if state != "cached_only" and 0 <= age <= CACHE_SECONDS else "stale"}
        result = {"listings": items, "total_matches": len(matching), "limit": limit, "offset": offset,
                  "next_offset": offset + limit if offset + limit < len(matching) else None,
                  "directory_status": state, "source": source,
                  "coverage": "SEC NYSE/Nasdaq directory candidates; company-equity type unverified",
                  "excluded_exchange_rows": len(rows) - len(supported)}
        unknowns = ["SEC directory does not establish security type; resolve a candidate before company-equity operations"] if items else []
        error = None
        if failure:
            code, message, retryable = failure
            error = {"code": code, "message": message, "retryable": retryable}
            unknowns.append("Directory refresh failed; returned archive may be stale and is not eligible for new resolution")
        status = "partial" if items else "unavailable" if failure else "complete"
        return envelope(self.market, result, status=status,
                        error=error, unknowns=unknowns, evidence=[source],
                        next_actions=[{"tool": "us_resolve_company", "query": r["listing_id"]} for r in items])

    def resolve(self, owner, query, exchange=None):
        self.listings._owner(owner)
        invalid = self._validate_query(query)
        if invalid:
            return invalid
        if exchange is not None and (not isinstance(exchange, str) or exchange.upper() not in _EXCHANGES):
            return self.failure("unsupported_exchange", "Only NYSE and Nasdaq listings are supported", status="unsupported")
        exchange = exchange.upper() if exchange else None
        query = query.strip().upper()
        if query.startswith(("NYSE:", "NASDAQ:")):
            prefix, query = query.split(":", 1)
            if exchange and exchange != prefix:
                return self.failure("invalid_input", "Listing prefix and exchange disagree", status="error")
            exchange = prefix
        from quant_brain.core.optional_yahoo import enabled
        if not enabled():
            return self.local_resolve(owner, query, exchange)
        try:
            rows, receipt, state, failure = self._directory(owner)
        except (ProviderUnavailable, ProviderAuthFailed, ProviderRateLimited, ValueError, TimeoutError, OSError) as exc:
            code, message, retryable = _error(exc)
            return self.failure(code, message, retryable=retryable)
        evidence = [{**receipt, "provider": "sec"}]
        if failure:
            code, message, retryable = failure
            return envelope(self.market, {"candidates": [], "directory_status": state}, status="unavailable",
                            error={"code": code, "message": message, "retryable": retryable}, evidence=evidence,
                            unknowns=["Directory refresh failed; stale archived eligibility cannot establish a listing"])
        rows = [{**r, "retrieved_at": receipt["retrieved_at"]} for r in rows]
        exact = [r for r in rows if query in (r["symbol"], r["entity_id"])]
        if exchange:
            if exact and not any(r["exchange"] == exchange for r in exact):
                return self.failure("unsupported_exchange", "SEC does not report this listing on the requested exchange", status="unsupported")
            exact = [r for r in exact if r["exchange"] == exchange]
        supported = [r for r in exact if r["exchange"] in _EXCHANGES]
        if exact and not supported:
            return self.failure("unsupported_exchange", "SEC reports no supported NYSE/Nasdaq listing for this input", status="unsupported")
        if not supported:
            candidates = [r for r in rows if r["exchange"] in _EXCHANGES and (not exchange or r["exchange"] == exchange)
                          and query.casefold() in r["name"].casefold()][:100]
            return envelope(self.market, {"candidates": candidates}, status="unavailable", evidence=evidence,
                            error={"code": "unresolved_identity", "message": "No exact supported directory ticker or issuer match; select a directory candidate", "retryable": False},
                            next_actions=[{"tool": "us_search_companies", "query": query}])
        if len(supported) != 1:
            return envelope(self.market, {"candidates": supported}, status="ambiguous", evidence=evidence,
                            error={"code": "ambiguous_identity", "message": "Issuer or ticker has multiple listings; select an exact listing ID", "retryable": False},
                            next_actions=[{"tool": "us_resolve_company", "query": r["listing_id"]} for r in supported])
        candidate = supported[0]

        def rejected(code, message, status="unavailable", provider_evidence=None):
            return envelope(self.market, {"candidates": [candidate]}, status=status,
                            error={"code": code, "message": message, "retryable": False},
                            evidence=[*evidence, *(provider_evidence or [])])

        try:
            info = _yahoo_metadata(candidate["symbol"])
        except Exception as exc:
            code, message, retryable = _error(exc)
            return envelope(self.market, {"candidates": [candidate]}, status="unavailable", evidence=evidence,
                            error={"code": code, "message": message, "retryable": retryable})
        if not isinstance(info, dict) or info.get("symbol") != candidate["symbol"]:
            return rejected("unresolved_identity", "Yahoo did not corroborate this exact SEC symbol; no alternate spelling was attempted")
        retrieved = _now().isoformat()
        provider_evidence = {"provider": "yahoo", "source_url": "https://finance.yahoo.com/quote/" + candidate["symbol"] + "/",
                             "retrieved_at": retrieved, "observed_at": None,
                             "symbol": info["symbol"], "exchange": info.get("exchange"),
                             "quote_type": info.get("quoteType"), "instrument_type": info.get("instrumentType")}
        asset_types = [info[k] for k in ("quoteType", "instrumentType") if info.get(k)]
        if not asset_types:
            return rejected("insufficient_evidence", "Provider did not supply an instrument type", provider_evidence=[provider_evidence])
        if any(t != "EQUITY" for t in asset_types):
            return rejected("unsupported_asset_class", "Provider does not identify this listing as a company equity", status="unsupported", provider_evidence=[provider_evidence])
        if not isinstance(info.get("exchange"), str) or info["exchange"] not in _YAHOO_EXCHANGES[candidate["exchange"]]:
            return rejected("unsupported_exchange", "Provider exchange is missing or differs from the SEC listing", status="unsupported", provider_evidence=[provider_evidence])
        currency = info.get("currency")
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
            currency = None
        listing = {**candidate, "security_type": "EQUITY", "identity_status": "resolved",
                   "retrieved_at": receipt["retrieved_at"], "currency": currency,
                   "provider_symbols": {"sec": candidate["symbol"], "yahoo": info["symbol"]},
                   "identity_evidence": [*evidence, provider_evidence]}
        try:
            listing = self.listings.put(owner, listing)
        except ValueError:
            return self.failure("unresolved_identity", "Stored listing issuer conflicts with the directory; explicit reviewed remapping is required")
        unknowns = ["Security identifier is not supplied by these sources"]
        if listing["share_class"] is None:
            unknowns.append("Share class is not supplied by these sources")
        if currency is None:
            unknowns.append("Listing currency is not supplied by the provider")
        return envelope(self.market, {"listing": listing}, evidence=[*evidence, provider_evidence],
                        unknowns=unknowns,
                        assumptions=["Directory eligibility and equity metadata do not establish financial-fact or price coverage"])
