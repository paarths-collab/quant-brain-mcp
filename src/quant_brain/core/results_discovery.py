"""Find a company's past NSE results documents through configurable search providers.

NSE's results feed only holds the latest filings across all issuers, so older
quarters drop out within hours. Public search engines index NSE's archive host.
Each provider below is enabled by its own environment variable, so operators can
enable several and compare them:

    QUANT_SEARXNG_URL       local SearXNG (free, no account; slow, may be throttled)
    BRAVE_SEARCH_API_KEY    Brave Search API
    TAVILY_API_KEY          Tavily search API
    SERPER_API_KEY          Serper (Google results) API
    EXA_API_KEY             Exa search API
    OPENAI_API_KEY          OpenAI Responses API with its web_search tool (agentic)
    OPENROUTER_API_KEY      OpenRouter chat completions with its web plugin (agentic)
    QUANT_CUSTOM_SEARCH_URL any other search API: an https URL template containing {query};
                            optional QUANT_CUSTOM_SEARCH_HEADER="Header-Name: value" for its key.
                            NSE results-document links are taken from anywhere in its JSON/text.
    QUANT_SEARCH_PROVIDERS  optional comma-separated order/subset, e.g. "tavily,searxng"

Agentic providers run a model that searches the web and cites pages. Only cited
or listed URLs matching the official NSE document patterns are used; the model's
text is never stored as evidence. Optional model overrides: OPENAI_SEARCH_MODEL,
OPENROUTER_SEARCH_MODEL.

This module only returns candidate URLs. Callers import each candidate through
the normal permission-checked retrieval and parser, which verify the issuer name
and NSE symbol inside the document. Search coverage is not completeness.
"""
from __future__ import annotations

import os
import re
import time
import urllib.parse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from quant_brain.core.financial_facts import ProviderUnavailable

# NSE's rendered Integrated Filing (Ind AS) results page and its XBRL instance.
RESULTS_DOCUMENT = re.compile(
    r"https://nsearchives\.nseindia\.com/corporate/"
    r"(?:ixbrl/INTEGRATED_FILING_INDAS_[0-9]{1,12}_([0-9]{14})_iXBRL_WEB\.html"
    r"|xbrl/INTEGRATED_FILING_INDAS_[0-9]{1,12}_([0-9]{14})_WEB\.xml)"
)
# Default order: plain search APIs, then agentic (model-backed) search, then free SearXNG.
PROVIDERS = ("exa", "brave", "tavily", "serper", "custom", "openai", "openrouter", "searxng")
AGENTIC = {"openai", "openrouter"}
_ENV = {"exa": "EXA_API_KEY", "brave": "BRAVE_SEARCH_API_KEY", "tavily": "TAVILY_API_KEY",
        "serper": "SERPER_API_KEY", "custom": "QUANT_CUSTOM_SEARCH_URL", "openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY",
        "searxng": "QUANT_SEARXNG_URL"}
DEFAULT_MODELS = {"openai": "gpt-5.5", "openrouter": "openrouter/auto"}
_ANY_DOCUMENT = re.compile(RESULTS_DOCUMENT.pattern.replace("^", ""))
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
SEARXNG_PAUSE_SECONDS = 3.0  # free engines throttle bursts; keyed APIs are not paced
MAX_RESULTS_PER_QUERY = 20


def filed_at(url: str) -> datetime | None:
    """Submission time encoded in an NSE archive name (ddmmyyyyHHMMSS, India time)."""
    match = RESULTS_DOCUMENT.fullmatch(url.strip()) if isinstance(url, str) else None
    if not match:
        return None
    stamp = match.group(1) or match.group(2)
    try:
        local = datetime.strptime(stamp, "%d%m%Y%H%M%S").replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    except ValueError:
        return None
    return local.astimezone(timezone.utc)


def configured_providers(requested: list[str] | None = None) -> list[str]:
    """Providers to use: an explicit request, else QUANT_SEARCH_PROVIDERS, else every configured one."""
    allowed = [p.strip().lower() for p in os.getenv("QUANT_SEARCH_PROVIDERS", "").split(",") if p.strip()]
    if requested is not None:
        if not isinstance(requested, list) or not requested or any(p not in PROVIDERS for p in requested):
            raise ValueError(f"providers must be a non-empty list drawn from {', '.join(PROVIDERS)}")
        names = list(dict.fromkeys(requested))
        # The operator's QUANT_SEARCH_PROVIDERS is an allowlist: a client cannot switch on
        # (possibly paid) providers the operator did not choose.
        outside = [p for p in names if allowed and p not in allowed]
        if outside:
            raise ValueError("these search providers are not enabled by the operator (QUANT_SEARCH_PROVIDERS): "
                             + ", ".join(outside))
        missing = [p for p in names if not os.getenv(_ENV[p], "").strip()]
        if missing:
            raise ValueError("requested search providers are not configured: "
                             + ", ".join(f"{p} (set {_ENV[p]})" for p in missing))
        return names
    order = allowed
    if any(p not in PROVIDERS for p in order):
        raise ValueError(f"QUANT_SEARCH_PROVIDERS may only list {', '.join(PROVIDERS)}")
    return [p for p in (order or PROVIDERS) if os.getenv(_ENV[p], "").strip()]


def _searxng_base() -> str:
    raw = os.getenv("QUANT_SEARXNG_URL", "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in {"http", "https"} or parts.hostname not in _LOCAL_HOSTS or parts.username or parts.password:
        raise ValueError("QUANT_SEARXNG_URL must be a loopback http(s) address without credentials")
    return raw


def _custom_url(query: str) -> str:
    template = os.getenv("QUANT_CUSTOM_SEARCH_URL", "").strip()
    if template.count("{query}") != 1:
        raise ValueError("QUANT_CUSTOM_SEARCH_URL must contain {query} exactly once")
    url = template.replace("{query}", urllib.parse.quote(query, safe=""))
    parts = urllib.parse.urlsplit(url)
    if parts.username or parts.password or not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS)):
        raise ValueError("QUANT_CUSTOM_SEARCH_URL must be https (or loopback http) without credentials in the URL")
    return url


def _custom_header() -> dict:
    raw = os.getenv("QUANT_CUSTOM_SEARCH_HEADER", "").strip()
    if not raw:
        return {}
    name, sep, value = raw.partition(":")
    if not sep or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", name.strip()) or not value.strip() or any(c in raw for c in "\r\n"):
        raise ValueError("QUANT_CUSTOM_SEARCH_HEADER must look like 'Header-Name: value'")
    return {name.strip(): value.strip()}


def _short_name(entity_name: str) -> str:
    """Plain words search engines match well: no legal suffix, punctuation or quotes."""
    words = re.sub(r"[^A-Za-z0-9 ]", " ", entity_name).split()
    while words and words[-1].lower() in {"limited", "ltd", "ltd."}:
        words.pop()
    return " ".join(words) or entity_name


def queries_for(entity_name: str, symbol: str) -> list[str]:
    short = _short_name(entity_name)
    return [
        f"site:nsearchives.nseindia.com {short} INTEGRATED_FILING_INDAS iXBRL",
        f"site:nsearchives.nseindia.com {short} Integrated Filing IndAS",
        f"nsearchives.nseindia.com ixbrl INTEGRATED_FILING_INDAS {short} {symbol}",
    ]


def agentic_prompt(entity_name: str, symbol: str) -> str:
    return (f"Find the official NSE Integrated Filing (Ind AS) quarterly financial results documents for "
            f"{entity_name} (NSE symbol {symbol}) for each of the last eight quarters, consolidated and standalone. "
            "They are hosted on nsearchives.nseindia.com as /corporate/ixbrl/INTEGRATED_FILING_INDAS_..._iXBRL_WEB.html "
            "pages or /corporate/xbrl/INTEGRATED_FILING_INDAS_..._WEB.xml files. Search as many times as needed and "
            "list every such exact URL you find, one per line. Do not invent URLs.")


def _urls_in(value) -> list[str]:
    """Every NSE results-document URL anywhere in a JSON response (citations, sources or text)."""
    found = []
    def walk(node):
        if isinstance(node, dict):
            for item in node.values(): walk(item)
        elif isinstance(node, list):
            for item in node: walk(item)
        elif isinstance(node, str):
            found.extend(m.group(0) for m in _ANY_DOCUMENT.finditer(node))
    walk(value)
    return list(dict.fromkeys(found))


def _search(provider: str, query: str, client: httpx.Client) -> list[str]:
    """Return result URLs; errors never include the API key."""
    key = os.getenv(_ENV[provider], "").strip()
    if provider == "exa":
        response = client.post("https://api.exa.ai/search", headers={"x-api-key": key},
                               json={"query": query.replace("site:nsearchives.nseindia.com ", ""),
                                     "numResults": MAX_RESULTS_PER_QUERY,
                                     "includeDomains": ["nsearchives.nseindia.com"]})
        rows = response.json().get("results", []) if response.status_code == 200 else None
        urls = [r.get("url") for r in rows or []]
    elif provider == "openai":
        response = client.post("https://api.openai.com/v1/responses", headers={"Authorization": f"Bearer {key}"},
                               json={"model": os.getenv("OPENAI_SEARCH_MODEL", "").strip() or DEFAULT_MODELS["openai"],
                                     "tools": [{"type": "web_search", "filters": {"allowed_domains": ["nsearchives.nseindia.com"]}}],
                                     "include": ["web_search_call.action.sources"], "input": query},
                               timeout=180)
        rows = response.json() if response.status_code == 200 else None
        urls = _urls_in(rows) if rows is not None else []
    elif provider == "openrouter":
        response = client.post("https://openrouter.ai/api/v1/chat/completions", headers={"Authorization": f"Bearer {key}"},
                               json={"model": os.getenv("OPENROUTER_SEARCH_MODEL", "").strip() or DEFAULT_MODELS["openrouter"],
                                     "plugins": [{"id": "web", "max_results": 10, "include_domains": ["nsearchives.nseindia.com"]}],
                                     "messages": [{"role": "user", "content": query}]},
                               timeout=180)
        rows = response.json() if response.status_code == 200 else None
        urls = _urls_in(rows) if rows is not None else []
    elif provider == "custom":
        response = client.get(_custom_url(query), headers=_custom_header())
        if response.status_code == 200:
            try:
                rows = response.json()
            except ValueError:
                rows = response.text[:2_000_000]
        else:
            rows = None
        urls = _urls_in(rows) if rows is not None else []
    elif provider == "searxng":
        response = client.get(f"{_searxng_base()}/search", params={"q": query, "format": "json"})
        rows = response.json().get("results", []) if response.status_code == 200 else None
        urls = [r.get("url") for r in rows or []]
    elif provider == "brave":
        response = client.get("https://api.search.brave.com/res/v1/web/search",
                              params={"q": query, "count": MAX_RESULTS_PER_QUERY},
                              headers={"X-Subscription-Token": key, "Accept": "application/json"})
        rows = response.json().get("web", {}).get("results", []) if response.status_code == 200 else None
        urls = [r.get("url") for r in rows or []]
    elif provider == "tavily":
        plain = query.replace("site:nsearchives.nseindia.com ", "")
        response = client.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                               json={"query": plain, "max_results": MAX_RESULTS_PER_QUERY,
                                     "include_domains": ["nsearchives.nseindia.com"]})
        rows = response.json().get("results", []) if response.status_code == 200 else None
        urls = [r.get("url") for r in rows or []]
    elif provider == "serper":
        response = client.post("https://google.serper.dev/search", headers={"X-API-KEY": key},
                               json={"q": query, "num": MAX_RESULTS_PER_QUERY})
        rows = response.json().get("organic", []) if response.status_code == 200 else None
        urls = [r.get("link") for r in rows or []]
    else:  # pragma: no cover - guarded by configured_providers
        raise ValueError("unknown provider")
    if rows is None:
        raise ProviderUnavailable(f"{provider} search returned HTTP {response.status_code}")
    return [u for u in urls[:MAX_RESULTS_PER_QUERY] if isinstance(u, str)]


def find_results_pages(entity_name: str, symbol: str, *, limit: int = 12, providers: list[str] | None = None,
                       compare: bool = False, search=None, timeout: float = 20.0, _transport=None) -> dict:
    """Return candidate NSE results-document URLs, newest first, with per-provider statistics.

    By default providers are tried in order until `limit` candidates are found. With
    `compare=True` every selected provider runs, so their coverage can be compared.
    `search(provider, query) -> list[str]` can be injected for tests.
    """
    if not isinstance(entity_name, str) or not 3 <= len(entity_name.strip()) <= 200:
        raise ValueError("entity_name must contain 3 to 200 characters")
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9._&-]{1,40}", symbol):
        raise ValueError("symbol must be an NSE symbol")
    if type(limit) is not int or not 1 <= limit <= 24:
        raise ValueError("limit must be 1-24")
    names = list(providers) if search is not None and providers else configured_providers(providers)
    queries = queries_for(entity_name, symbol)
    found: dict[str, dict] = {}
    stats = []
    client = httpx.Client(timeout=timeout, follow_redirects=False, transport=_transport,
                          headers={"User-Agent": "QuantBrainResearch/1.0"}) if search is None else None
    try:
        for provider in names:
            row = {"provider": provider, "queries": 0, "results": 0, "results_documents": 0, "errors": []}
            for index, query in enumerate([agentic_prompt(entity_name, symbol)] if provider in AGENTIC else queries):
                if provider == "searxng" and index and search is None:
                    time.sleep(SEARXNG_PAUSE_SECONDS)
                row["queries"] += 1
                try:
                    urls = search(provider, query) if search is not None else _search(provider, query, client)
                except Exception as exc:  # one failed query must not hide the others
                    row["errors"].append(str(exc)[:160] if isinstance(exc, (ProviderUnavailable, ValueError)) else type(exc).__name__)
                    continue
                row["results"] += len(urls)
                for url in urls:
                    stamp = filed_at(url)
                    if stamp is None:
                        continue
                    row["results_documents"] += 1
                    item = found.setdefault(url.strip(), {"url": url.strip(), "filed_at": stamp.isoformat(), "found_by": []})
                    if provider not in item["found_by"]:
                        item["found_by"].append(provider)
            stats.append(row)
            if not compare and len(found) >= limit:
                break
    finally:
        if client is not None:
            client.close()
    ordered = sorted(found.values(), key=lambda item: item["filed_at"], reverse=True)[:limit]
    return {"candidates": ordered, "queries": queries, "providers": stats, "coverage": "search_engine_index_only"}
