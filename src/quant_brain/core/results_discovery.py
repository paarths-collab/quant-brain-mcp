"""Find a company's past NSE results pages through a local SearXNG search.

NSE's results feed only holds the latest filings across all issuers, so older
quarters drop out within hours. Public search engines index NSE's archive host,
including the rendered Integrated Filing (Ind AS) results pages. This module asks
a local SearXNG instance for those pages and keeps only exact archive URLs of that
one page type. It never downloads anything itself: callers import each candidate
through the normal permission-checked retrieval and parser, which verify the
issuer name and NSE symbol inside the page. Search coverage is not completeness.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from quant_brain.core.financial_facts import ProviderUnavailable

RESULTS_PAGE = re.compile(
    r"https://nsearchives\.nseindia\.com/corporate/ixbrl/"
    r"INTEGRATED_FILING_INDAS_[0-9]{1,12}_([0-9]{14})_iXBRL_WEB\.html"
)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_QUERIES = 4
MAX_RESULTS_PER_QUERY = 40


def searxng_url() -> str:
    """The configured local SearXNG base URL; only loopback HTTP(S) is accepted."""
    raw = os.getenv("QUANT_SEARXNG_URL", "").strip().rstrip("/")
    if not raw:
        raise ProviderUnavailable(
            "Results history search needs a local SearXNG instance; set QUANT_SEARXNG_URL "
            "(for example http://127.0.0.1:8888)")
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in {"http", "https"} or parts.hostname not in _LOCAL_HOSTS or parts.username or parts.password:
        raise ValueError("QUANT_SEARXNG_URL must be a loopback http(s) address without credentials")
    return raw


def _filed_at(stamp: str) -> datetime:
    """NSE archive names carry the submission time as ddmmyyyyHHMMSS in India time."""
    local = datetime.strptime(stamp, "%d%m%Y%H%M%S").replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    return local.astimezone(timezone.utc)


def _search(base: str, query: str, timeout: float) -> list[str]:
    url = f"{base}/search?" + urllib.parse.urlencode({"q": query, "format": "json"})
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "QuantBrainResearch/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - loopback only
        payload = json.loads(response.read(2_000_000).decode("utf-8"))
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise ProviderUnavailable("search returned an unexpected response")
    return [r.get("url", "") for r in results[:MAX_RESULTS_PER_QUERY] if isinstance(r, dict)]


def find_results_pages(entity_name: str, symbol: str, *, limit: int = 12, timeout: float = 20.0,
                       search=None) -> dict:
    """Return candidate NSE results-page URLs, newest first, with the queries used.

    `search(query) -> list[str]` can be injected for tests; by default the local
    SearXNG JSON API is used. Candidates may belong to other issuers; the importer
    rejects any page whose company name or symbol does not match.
    """
    if not isinstance(entity_name, str) or not 3 <= len(entity_name.strip()) <= 200:
        raise ValueError("entity_name must contain 3 to 200 characters")
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9._&-]{1,40}", symbol):
        raise ValueError("symbol must be an NSE symbol")
    if type(limit) is not int or not 1 <= limit <= 24:
        raise ValueError("limit must be 1-24")
    if search is None:
        base = searxng_url()
        search = lambda query: _search(base, query, timeout)  # noqa: E731
    name = " ".join(entity_name.split())
    queries = [
        f'site:nsearchives.nseindia.com "{name}" Integrated Filing IndAS financial results',
        f"site:nsearchives.nseindia.com {symbol} INTEGRATED_FILING_INDAS iXBRL",
        f'nsearchives.nseindia.com ixbrl "{name}" integrated filing financials',
        f"{name} NSE integrated filing financials iXBRL",
    ][:MAX_QUERIES]
    found: dict[str, datetime] = {}
    failures = []
    for query in queries:
        try:
            urls = search(query)
        except Exception as exc:  # one failed query must not hide the others
            failures.append({"query": query, "reason": str(exc)[:200] or type(exc).__name__})
            continue
        for url in urls:
            match = RESULTS_PAGE.fullmatch(url.strip()) if isinstance(url, str) else None
            if match:
                try:
                    found.setdefault(match.group(0), _filed_at(match.group(1)))
                except ValueError:
                    continue
    if failures and len(failures) == len(queries):
        raise ProviderUnavailable("every results-history search failed: " + failures[0]["reason"])
    ordered = sorted(found.items(), key=lambda item: item[1], reverse=True)[:limit]
    return {
        "candidates": [{"url": url, "filed_at": filed.isoformat()} for url, filed in ordered],
        "queries": queries,
        "search_failures": failures,
        "coverage": "search_engine_index_only",
    }
