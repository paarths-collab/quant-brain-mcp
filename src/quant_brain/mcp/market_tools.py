"""Explicit market-bound MCP wrappers; shared engines retain financial checks."""
from __future__ import annotations
import json
from quant_brain.core.http_security import authenticated_owner


def _call(market, method, **kwargs):
    from quant_brain.core.thesis_runtime import get_thesis_service
    from quant_brain.core.financial_facts import FactContractError
    owner = authenticated_owner.get()
    if not owner:
        return {"error": "Authentication required", "code": "authentication_required"}
    try:
        # Client-supplied results documents may carry their bytes (base64).
        if len(json.dumps(kwargs, allow_nan=False)) > (8 * 1024 * 1024 if method == 'import_results_pages' else 65536):
            raise ValueError("Market request exceeds its size limit")
        path = get_thesis_service().store.path
        if market == "NSE":
            from quant_brain.markets.nse import NSEAdapter
            adapter = NSEAdapter(path)
        else:
            from quant_brain.markets.us import USAdapter
            adapter = USAdapter(path)
        return getattr(adapter, method)(owner, **kwargs)
    except FactContractError as exc:
        return {"error": exc.message, "code": exc.code}
    except ValueError as exc:
        code = getattr(exc, "code", "invalid_input")
        return {"error": str(exc)[:800], "code": code,
                "next_actions": [{"tool": market.lower() + "_resolve_company"}] if code == "stale_evidence" else []}
    except Exception:
        return {"error": "Market research unavailable; stored evidence was preserved", "code": "market_unavailable"}


def nse_search_companies(query: str = '', limit: int = 50, offset: int = 0, refresh: bool = False) -> dict:
    """NSE: Search owned local listings by default; refresh=True explicitly requests optional Yahoo discovery. No NSE directory download."""
    return _call('NSE', 'search', query=query, limit=limit, offset=offset, refresh=refresh)


def nse_resolve_company(query: str, exchange: str | None = None, refresh: bool = False) -> dict:
    """NSE: Resolve local identity; refresh=True corroborates an exact symbol using opted-in Yahoo. User assertions remain unverified."""
    return _call('NSE', 'resolve', query=query, exchange=exchange, refresh=refresh)


def nse_get_quote(listing_id: str) -> dict:
    """NSE: Get a resolved listing quote with provider and observation freshness; retrieval time is not observation time."""
    return _call('NSE', 'quote', listing_id=listing_id)


def nse_get_history(listing_id: str, period: str = '1y') -> dict:
    """NSE: Read adjusted daily price history for a resolved listing; missing sessions are not filled."""
    return _call('NSE', 'history', listing_id=listing_id, period=period)


def nse_discover_company_filings(entity_id: str) -> dict:
    """NSE: Discover disclosures from the owned configured reviewed feed; missing configuration is explicit."""
    return _call('NSE', 'discover', entity_id=entity_id)


def nse_sync_company_filings(entity_id: str, as_of: str | None = None, max_filings: int = 8) -> dict:
    """NSE: Synchronize permitted configured filing sources for a resolved issuer; stores evidence."""
    return _call('NSE', 'sync', entity_id=entity_id, as_of=as_of, max_filings=max_filings)


def nse_load_results_history(entity_id: str, max_documents: int = 8, as_of: str | None = None,
                             providers: list[str] | None = None, compare: bool = False) -> dict:
    """NSE: Load past quarterly results from the recorded NSE feed index and configured search providers (brave/tavily/serper/searxng); compare=True runs every selected provider. Returns client_search guidance when quarters are missing."""
    return _call('NSE', 'results_history', entity_id=entity_id, max_documents=max_documents, as_of=as_of,
                 providers=providers, compare=compare)


def nse_import_results_pages(entity_id: str, pages: list[dict], as_of: str | None = None) -> dict:
    """NSE: Import 1-12 official NSE results pages/XBRL files a client found ({url, optional content_base64}); each is verified before storage."""
    return _call('NSE', 'import_results_pages', entity_id=entity_id, pages=pages, as_of=as_of)


def nse_get_company_financials(entity_id: str, as_of: str, basis: str = 'consolidated', currency: str | None = None) -> dict:
    """NSE: Read typed stored financials and compatible changes; derived facts may be persisted."""
    return _call('NSE', 'financials', entity_id=entity_id, as_of=as_of, basis=basis, currency=currency)


def nse_get_readiness(entity_id: str, operation: str, metrics: list[str], as_of: str, period: str = 'annual', basis: str = 'consolidated', currency: str | None = None) -> dict:
    """NSE: Check company_review, peer_comparison or earnings_changes readiness for requested metrics; preserves gaps and source references."""
    return _call('NSE', 'readiness', entity_id=entity_id, operation=operation, metrics=metrics, as_of=as_of, period=period, basis=basis, currency=currency)


def nse_compare_peers(entity_ids: list[str], metrics: list[str], as_of: str, period: str = 'annual', basis: str = 'consolidated', currency: str | None = None) -> dict:
    """NSE: Compare owned issuer facts with explicit periods and units; missing peers remain unknown."""
    return _call('NSE', 'peers', entity_ids=entity_ids, metrics=metrics, as_of=as_of, period=period, basis=basis, currency=currency)


def us_search_companies(query: str = '', limit: int = 50, offset: int = 0, refresh: bool = False) -> dict:
    """US: Search the supported listing directory; metadata coverage is separate from financial coverage."""
    return _call('US', 'search', query=query, limit=limit, offset=offset, refresh=refresh)


def us_resolve_company(query: str, exchange: str | None = None) -> dict:
    """US: Resolve an exact supported listing and stable issuer; ambiguity never selects the first candidate."""
    return _call('US', 'resolve', query=query, exchange=exchange)


def us_get_quote(listing_id: str) -> dict:
    """US: Get a resolved listing quote with provider and observation freshness; retrieval time is not observation time."""
    return _call('US', 'quote', listing_id=listing_id)


def us_get_history(listing_id: str, period: str = '1y') -> dict:
    """US: Read adjusted daily price history for a resolved listing; missing sessions are not filled."""
    return _call('US', 'history', listing_id=listing_id, period=period)


def us_discover_company_filings(entity_id: str) -> dict:
    """US: Discover disclosures from the owned configured reviewed feed; missing configuration is explicit."""
    return _call('US', 'discover', entity_id=entity_id)


def us_sync_company_filings(entity_id: str, as_of: str | None = None, max_filings: int = 8) -> dict:
    """US: Synchronize permitted configured filing sources for a resolved issuer; stores evidence."""
    return _call('US', 'sync', entity_id=entity_id, as_of=as_of, max_filings=max_filings)


def us_get_company_financials(entity_id: str, as_of: str, basis: str = 'consolidated', currency: str | None = None) -> dict:
    """US: Read typed stored financials and compatible changes; derived facts may be persisted."""
    return _call('US', 'financials', entity_id=entity_id, as_of=as_of, basis=basis, currency=currency)


def us_get_readiness(entity_id: str, operation: str, metrics: list[str], as_of: str, period: str = 'annual', basis: str = 'consolidated', currency: str | None = None) -> dict:
    """US: Check company_review, peer_comparison or earnings_changes readiness for requested metrics; preserves gaps and source references."""
    return _call('US', 'readiness', entity_id=entity_id, operation=operation, metrics=metrics, as_of=as_of, period=period, basis=basis, currency=currency)


def us_compare_peers(entity_ids: list[str], metrics: list[str], as_of: str, period: str = 'annual', basis: str = 'consolidated', currency: str | None = None) -> dict:
    """US: Compare owned issuer facts with explicit periods and units; missing peers remain unknown."""
    return _call('US', 'peers', entity_ids=entity_ids, metrics=metrics, as_of=as_of, period=period, basis=basis, currency=currency)


def register_market_tools(decorator):
    return {name: decorator("company_research")(globals()[name]) for name in ['nse_search_companies', 'nse_resolve_company', 'nse_get_quote', 'nse_get_history', 'nse_discover_company_filings', 'nse_sync_company_filings', 'nse_load_results_history', 'nse_import_results_pages', 'nse_get_company_financials', 'nse_get_readiness', 'nse_compare_peers', 'us_search_companies', 'us_resolve_company', 'us_get_quote', 'us_get_history', 'us_discover_company_filings', 'us_sync_company_filings', 'us_get_company_financials', 'us_get_readiness', 'us_compare_peers']}
