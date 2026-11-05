"""Local NSE catalog with optional exact-symbol Yahoo corroboration."""
from __future__ import annotations
from datetime import datetime, timezone
import re
from urllib.parse import quote
from quant_brain.core.optional_yahoo import enabled, require_enabled, yf
from quant_brain.markets.base import BaseMarketAdapter, envelope
from quant_brain.markets.us import _yahoo_metadata, _error


def _prior_name(prior, symbol):
    """A stored name that is only the ticker is a placeholder, not a company name."""
    name = (prior or {}).get("name")
    return name if name and name.strip().upper() != symbol.upper() else None


_NAME_LOOKUP_FAILED: dict[str, float] = {}
_NAME_LOOKUP_BACKOFF_SECONDS = 600


def _official_name(path, owner, symbol):
    """Company name from NSE's official listing directory when the price feed gives none.

    Results documents are matched on company name and symbol, so a listing must
    never be saved under a bare ticker when the official name is available. The
    directory is an opted-in official source, never a mandatory download.
    """
    import os
    import time
    if os.getenv("QUANT_EXCHANGE_FETCH_ENABLED") != "1":
        return None
    if time.monotonic() - _NAME_LOOKUP_FAILED.get(owner, -1e9) < _NAME_LOOKUP_BACKOFF_SECONDS:
        return None  # a recent download failed; do not make every resolve wait for it again
    from quant_brain.core.company_universe import CompanyUniverse
    universe = CompanyUniverse(path)

    def exact(refresh):
        offset, names = 0, set()
        while offset is not None and offset <= 1000:
            page = universe.lookup_listed_companies(owner, "IN", query="IN:" + symbol, limit=100, offset=offset, refresh=refresh)
            names |= {i["entity_name"] for i in page.get("issuers", []) if symbol in i.get("tickers", [])}
            offset = page.get("next_offset")
            refresh = False
            stale = (page.get("source") or {}).get("cache_age_seconds", 0) > 86400
        return names, stale

    try:
        names, stale = exact(False)
        if not names and stale:
            names, _ = exact(True)  # newly listed companies appear only in a fresh directory
    except Exception:
        _NAME_LOOKUP_FAILED[owner] = time.monotonic()
        return None
    return names.pop() if len(names) == 1 else None


class NSEAdapter(BaseMarketAdapter):
    market = "NSE"

    def _failure(self, code, message, *, status="unavailable", retryable=False, result=None):
        return envelope(self.market, result=result, status=status,
                        error={"code": code, "message": message, "retryable": retryable})

    def _query(self, owner, query, *, empty=False):
        if not isinstance(owner, str) or not owner.strip():
            return None, self._failure("invalid_input", "Authenticated owner required", status="error")
        if not isinstance(query, str) or len(query) > 200 or (not empty and not query.strip()):
            return None, self._failure("invalid_input", "Supply a bounded company query", status="error")
        query = query.strip()
        upper = query.upper()
        if upper.startswith(("US:", "NYSE:", "NASDAQ:", "BSE:")) or upper.endswith(".BO"):
            return None, self._failure("wrong_market", "This operation accepts NSE listings only", status="unsupported")
        if ":" in upper and not upper.startswith(("NSE:", "IN:")):
            return None, self._failure("unsupported_exchange", "Unsupported exchange namespace", status="unsupported")
        if ":" in upper and (upper.count(":") != 1 or not upper.split(":", 1)[1]):
            return None, self._failure("invalid_input", "Supply an exact listing or issuer identifier", status="error")
        if any(x in upper for x in ("=X", "=F")) or upper.startswith("^") or upper.endswith(("-USD", "-USDT")):
            return None, self._failure("unsupported_asset_class", "Only supported company equities are accepted", status="unsupported")
        if not any(c.isspace() for c in upper) and upper.endswith((
            ".L", ".AX", ".TO", ".V", ".HK", ".N", ".O", ".DE", ".F",
            ".PA", ".AS", ".MI", ".MC", ".SW", ".ST", ".OL", ".CO",
            ".HE", ".BR", ".LS", ".T", ".KS", ".KQ", ".TW", ".TWO",
            ".SI", ".JK", ".KL", ".BK", ".SS", ".SZ", ".SA", ".MX", ".JO",
        )):
            return None, self._failure("wrong_market", "Foreign exchange suffix is not an NSE listing", status="unsupported")
        if upper.startswith("NSE:"):
            upper = upper[4:]
        if upper.endswith(".NS"):
            upper = upper[:-3]
        return upper, None


    def search(self, owner, query="", limit=50, offset=0, refresh=False):
        normalized, error = self._query(owner, query, empty=True)
        if error:
            return error
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 20000 or type(refresh) is not bool:
            return self._failure("invalid_input", "limit must be 1–100, offset 0–20000 and refresh boolean", status="error")
        if not refresh:
            return self.local_search(owner, normalized, limit, offset)
        if not normalized or normalized.startswith("IN:") or offset:
            return self._failure("invalid_input", "Provider discovery needs a nonempty name/symbol and offset=0; it is not a full exchange directory", status="error")
        try:
            require_enabled()
            raw = yf.Search(normalized, max_results=min(limit, 50), news_count=0,
                            enable_fuzzy_query=False, timeout=10).quotes
            if not isinstance(raw, list):
                raise ValueError("Invalid provider search response")
        except Exception as exc:
            code, message, retryable = _error(exc)
            return self._failure(code, message, retryable=retryable)
        candidates = []
        for row in raw[:50]:
            if not isinstance(row, dict):
                continue
            symbol = row.get("symbol", "")
            if (not isinstance(symbol, str) or not symbol.endswith(".NS") or
                    not re.fullmatch(r"[A-Z0-9][A-Z0-9.&-]{0,39}", symbol[:-3]) or
                    row.get("exchange") not in {"NSE", "NSI"} or row.get("quoteType") != "EQUITY"):
                continue
            candidates.append({"listing_id": "NSE:" + symbol[:-3], "symbol": symbol[:-3],
                               "name": row.get("longname") or row.get("shortname"),
                               "provider_symbol": symbol, "identity_status": "unresolved",
                               "source": "yahoo_search", "exchange": "NSE"})
        return envelope(self.market, {"listings": candidates, "coverage": "bounded_yahoo_search_candidates",
            "total_matches": len(candidates), "next_offset": None, "network_used": True},
            status="partial", unknowns=["Search candidates are not an official directory or verified listing identities."],
            evidence=[{"provider": "yahoo", "retrieved_at": datetime.now(timezone.utc).isoformat()}],
            next_actions=[{"tool": "nse_resolve_company", "query": x["listing_id"], "refresh": True} for x in candidates])

    def resolve(self, owner, query, exchange=None, refresh=False):
        normalized, error = self._query(owner, query)
        if error:
            return error
        if type(refresh) is not bool:
            return self._failure("invalid_input", "refresh must be boolean", status="error")
        if exchange is not None and exchange != "NSE":
            return self._failure("wrong_market" if isinstance(exchange, str) and exchange in {"NYSE", "NASDAQ", "BSE"} else "unsupported_exchange",
                                 "Only NSE is supported by this resolver", status="unsupported")
        local = self.local_resolve(owner, normalized, "NSE")
        if not refresh and (not local["error"] or local["status"] == "ambiguous" or not enabled()):
            return local
        if local["status"] == "ambiguous":
            return local
        prior = (local.get("result") or {}).get("listing")
        symbol = prior["symbol"] if prior else normalized
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.&-]{0,39}", symbol):
            return self._failure("unresolved_identity", "Select an exact NSE symbol from local records or optional provider search; names and unknown issuer IDs are not guessed")
        provider_symbol = symbol + ".NS"
        try:
            require_enabled()
            info = _yahoo_metadata(provider_symbol)
        except Exception as exc:
            code, message, retryable = _error(exc)
            return self._failure(code, message, retryable=retryable)
        if not isinstance(info, dict) or info.get("symbol") != provider_symbol:
            return self._failure("unresolved_identity", "Provider did not confirm the exact requested symbol; no alternate symbol was tried")
        if info.get("exchange") not in {"NSE", "NSI"}:
            return self._failure("wrong_market", "Provider exchange does not match NSE", status="unsupported")
        asset_types = [info[k] for k in ("quoteType", "instrumentType") if info.get(k)]
        if not asset_types or any(value != "EQUITY" for value in asset_types):
            return self._failure("unsupported_asset_class", "Provider must explicitly identify a company equity", status="unsupported")
        source_url = "https://finance.yahoo.com/quote/" + quote(provider_symbol, safe="") + "/"
        retrieved = datetime.now(timezone.utc).isoformat()
        currency = info.get("currency")
        if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
            currency = None
        isin = info.get("isin")
        if not isinstance(isin, str) or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
            isin = None
        item = {"listing_id": "NSE:" + symbol, "entity_id": prior["entity_id"] if prior else "IN:" + symbol,
                "market": "NSE", "country": "IN", "exchange": "NSE", "symbol": symbol,
                "name": info.get("longName") or info.get("shortName") or _prior_name(prior, symbol) or _official_name(self.path, owner, symbol) or symbol,
                "security_type": "EQUITY", "security_id": isin or (prior or {}).get("security_id"),
                "share_class": None, "currency": currency, "provider_symbols": {"yahoo": provider_symbol},
                "source_url": source_url, "retrieved_at": retrieved, "identity_status": "resolved",
                "identity_basis": info.get("metadata_source", "yahoo_metadata"), "verification_status": "provider_reported"}
        if isin:
            item["isin"] = isin
        elif prior and prior.get("isin"):
            item["isin"] = prior["isin"]
        if prior and not isin and prior.get("security_id"):
            item["retained_security_identifier_source"] = {"source_url": prior["source_url"], "retrieved_at": prior["retrieved_at"], "identity_basis": prior.get("identity_basis")}
        evidence = {"provider": "yahoo", "source_url": source_url, "retrieved_at": retrieved,
                    "symbol": provider_symbol, "exchange": info["exchange"], "quote_type": info["quoteType"] if info.get("quoteType") else info["instrumentType"]}
        item["identity_evidence"] = [evidence]
        try:
            item = self.listings.put(owner, item)
        except ValueError as exc:
            return self._failure("identity_conflict", str(exc))
        return envelope(self.market, {"listing": item, "coverage": "provider_reported_identity", "network_used": True},
                        evidence=[evidence], unknowns=["Yahoo identity metadata is not direct NSE verification or financial coverage; missing identifiers/currency remain unknown."],
                        next_actions=[{"tool": "nse_get_readiness"}])
