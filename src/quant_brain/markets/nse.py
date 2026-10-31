"""Strict NSE company-equity identity from the archived official directory."""
from __future__ import annotations

from datetime import datetime, timezone
import csv
import io
import re

from quant_brain.core.company_universe import CompanyUniverse
from quant_brain.core.filing_retrieval import RetrievalService
from quant_brain.core.financial_facts import (
    ProviderAuthFailed, ProviderRateLimited, ProviderUnavailable,
)
from quant_brain.core.source_permissions import SourcePermissionRequired
from quant_brain.markets.base import BaseMarketAdapter, envelope


DIRECTORY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
SUPPORTED_SERIES = frozenset({"EQ"})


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

    def _directory(self, owner, refresh):
        # The existing service owns permissions, limits, validation and archival.
        directory = CompanyUniverse(self.path).lookup_listed_companies(
            owner, "IN", limit=100, refresh=refresh)
        source = directory["source"]
        if source.get("source_url") != DIRECTORY_URL:
            raise ProviderUnavailable("NSE directory source could not be verified")
        body, receipt = RetrievalService(self.path).read(owner, "DIRECTORY:IN", source["archive_id"])
        if receipt.get("retrieved_at") != source.get("retrieved_at"):
            raise ProviderUnavailable("NSE directory archive provenance changed")
        reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
        reader.fieldnames = [field.strip().upper() for field in (reader.fieldnames or [])]
        # The common directory API intentionally exposes issuer metadata only;
        # inspect the same archived bytes for security series and source ISIN.
        rows = []
        for index, row in enumerate(reader):
            if index >= 20000:
                break
            rows.append({str(key).strip().upper(): (value or "").strip()
                         for key, value in row.items() if key is not None})
        return directory, rows

    def _make_listing(self, owner, row, source, eligible=True):
        symbol = row["SYMBOL"].upper()
        prior = self.listings.get(owner, "NSE:" + symbol)
        item = {
            "listing_id": "NSE:" + symbol,
            "entity_id": prior["entity_id"] if prior else "IN:" + symbol,
            "market": self.market, "country": "IN", "exchange": "NSE",
            "symbol": symbol, "name": row["NAME OF COMPANY"],
            "security_type": "EQUITY", "series": row["SERIES"].upper(),
            "security_id": None, "share_class": None, "currency": None,
            "provider_symbols": {"yahoo": symbol + ".NS"},
            "source_url": source["source_url"], "retrieved_at": source["retrieved_at"],
            "source": dict(source), "identity_status": "resolved" if eligible else "unresolved",
        }
        isin = row.get("ISIN NUMBER") or row.get("ISIN")
        if isin and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
            item["security_id"] = isin
            item["isin"] = isin
        return self.listings.put(owner, item) if eligible else item

    def search(self, owner, query="", limit=50, offset=0, refresh=False):
        normalized, error = self._query(owner, query, empty=True)
        if error:
            return error
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 20000 or type(refresh) is not bool:
            return self._failure("invalid_input", "limit must be 1–100, offset 0–20000 and refresh boolean", status="error")
        try:
            directory, rows = self._directory(owner, refresh)
            stamp = datetime.fromisoformat(directory["source"]["retrieved_at"].replace("Z", "+00:00"))
            age = (datetime.now(timezone.utc) - stamp).total_seconds()
            if not refresh and not 0 <= age <= 86400:
                directory, rows = self._directory(owner, True)

        except SourcePermissionRequired as exc:
            return self._failure("permission_denied", str(exc))
        except (ProviderAuthFailed, ProviderRateLimited, ProviderUnavailable) as exc:
            return self._failure("provider_rate_limited" if isinstance(exc, ProviderRateLimited) else exc.code, str(exc), retryable=isinstance(exc, (ProviderRateLimited, ProviderUnavailable)))
        except (ValueError, UnicodeError, csv.Error, KeyError, TimeoutError, OSError):
            return self._failure("provider_unavailable", "NSE directory or archived evidence is unavailable", retryable=True)

        source = directory["source"]
        # Include stored stable issuer aliases when a listing already has one.
        aliases = self.listings.search(owner, self.market, normalized, limit=100)["listings"] if normalized.startswith("IN:") else []
        alias_ids = {item["listing_id"] for item in aliases if item["entity_id"].upper() == normalized}
        matching, omitted = [], []
        for row in rows:
            symbol, name = row.get("SYMBOL", "").upper(), row.get("NAME OF COMPANY", "")
            if normalized not in ("IN:" + symbol + " " + name + " " + symbol).upper() and "NSE:" + symbol not in alias_ids:
                continue
            series = row.get("SERIES", "").upper()
            if series not in SUPPORTED_SERIES or not re.fullmatch(r"[A-Z0-9][A-Z0-9.&-]{0,39}", symbol):
                omitted.append({"symbol": symbol, "series": series or None,
                                "reason": "unsupported_series" if series else "unknown_security_type"})
                continue
            matching.append(row)
        matching.sort(key=lambda row: (row["NAME OF COMPANY"].casefold(), row["SYMBOL"]))
        listings = [self._make_listing(owner, row, source, eligible=directory["status"] != "cached_only") for row in matching[offset:offset + limit]]
        unknowns = []
        if directory.get("warning"):
            unknowns.append(directory["warning"])
        if omitted:
            unknowns.append("Only evidenced EQ-series company equities are supported; other or unknown series were omitted.")
        if directory.get("truncated"):
            unknowns.append("The official directory exceeds the bounded 20000-row coverage.")
        result = {
            "listings": listings, "total_matches": len(matching), "limit": limit, "offset": offset,
            "next_offset": offset + limit if offset + limit < len(matching) else None,
            "coverage": "official_directory_metadata_only", "directory_status": directory["status"],
            "source": source, "omitted": omitted, "truncated": directory.get("truncated", False),
        }
        evidence = [{"source_id": source["archive_id"], "source_url": source["source_url"],
                     "provider": "NSE", "retrieved_at": source["retrieved_at"],
                     "observed_at": None, "kind": "reported", "sha256": source["sha256"]}]
        status = "partial" if listings and unknowns else "complete"
        if not listings and (omitted or directory["status"] == "cached_only"):
            status = "unavailable"
        return envelope(self.market, result=result, status=status, unknowns=unknowns, evidence=evidence,
                        next_actions=["nse_resolve_company"] if listings else [])

    def resolve(self, owner, query, exchange=None):
        normalized, error = self._query(owner, query)
        if error:
            return error
        if exchange is not None and exchange != "NSE":
            code = "wrong_market" if isinstance(exchange, str) and exchange in {"NYSE", "NASDAQ", "BSE"} else "unsupported_exchange"
            return self._failure(code, "The requested exchange is not supported by NSE", status="unsupported")
        # A name is discovery only. Enumerate every bounded page so an issuer's
        # second listing cannot be hidden by the search page size.
        searched = self.search(owner, query, limit=100, refresh=True)
        if searched.get("error"):
            return searched
        if searched["result"]["directory_status"] == "cached_only":
            searched["status"] = "unavailable"
            searched["error"] = {"code": "stale_evidence", "message": "Fresh NSE listing confirmation unavailable", "retryable": True}
            return searched
        candidates = list(searched["result"]["listings"])
        next_offset = searched["result"]["next_offset"]
        while next_offset is not None:
            page = self.search(owner, query, limit=100, offset=next_offset)
            if page.get("error"):
                return page
            candidates.extend(page["result"]["listings"])
            next_offset = page["result"]["next_offset"]
        exact = [item for item in candidates if normalized in {item["symbol"], item["entity_id"].upper()}]
        if len(exact) == 1:
            searched["result"] = {"listing": exact[0], "coverage": "official_directory_metadata_only",
                                  "directory_status": searched["result"]["directory_status"],
                                  "source": searched["result"]["source"]}
            searched["next_actions"] = ["nse_get_readiness", "nse_get_quote", "nse_get_history"]
            return searched
        if exact or candidates:
            searched["status"] = "ambiguous"
            searched["result"]["candidates"] = exact or candidates
            searched["error"] = {"code": "ambiguous_identity", "message": "Select an exact NSE listing_id from the candidates", "retryable": False}
            return searched
        searched["status"] = "unavailable"
        code = "stale_evidence" if searched["result"]["directory_status"] == "cached_only" else "unresolved_identity"
        searched["error"] = {"code": code, "message": "No eligible exact NSE listing was established", "retryable": code == "stale_evidence"}
        return searched
