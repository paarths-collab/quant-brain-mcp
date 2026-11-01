"""Owner-scoped local research workspace tools."""
from quant_brain.core.http_security import authenticated_owner


def _call(method, **kwargs):
    from quant_brain.core.web_research import ResearchWorkspace
    from quant_brain.core.financial_facts import FactContractError
    owner = authenticated_owner.get()
    if not owner:
        return {'status': 'unavailable', 'error': {'code': 'authentication_required'}}
    try:
        return getattr(ResearchWorkspace(), method)(owner, **kwargs)
    except FactContractError as exc:
        return {'status': 'unavailable', 'error': {'code': exc.code, 'message': exc.message}}
    except (ValueError, TypeError):
        return {'status': 'unavailable', 'error': {'code': 'invalid_input_or_configuration',
            'message': 'Check inputs, web opt-in, loopback search configuration, permissions and local capacity'}}
    except Exception:
        return {'status': 'unavailable', 'error': {'code': 'storage_unavailable', 'message': 'Research storage unavailable'}}


def create_research_run(question: str) -> dict:
    """Create a private local research run. Stores the question; no model or network call."""
    return _call('create', question=question)


def search_web(run_id: str, query: str, domains: list[str] | None = None, limit: int = 5) -> dict:
    """Search via local SearXNG, narrower Wikipedia fallback, then exact-query owned stale cache.

    Requires QUANT_WEB_ENABLED=1. No paid API, fabricated sources or generated answers.
    domains filters results by exact host/subdomain; snippets are unverified leads.
    Provider/coverage/fallback attempts are recorded; dates remain unknown unless fetched.
    """
    return _call('search', run_id=run_id, query=query, domains=domains, limit=limit)


def fetch_web_source(run_id: str, url: str) -> dict:
    """Fetch bounded public HTTPS HTML/text/PDF evidence and freeze a hashed text snapshot.

    Public DNS is pinned; every redirect rechecked; no cookies, credentials or proxies.
    Permission denials are not bypassed. Retry transient failures, then return an explicitly
    stale same-URL snapshot from this owned run if available. No automatic financial facts.
    """
    return _call('fetch', run_id=run_id, url=url)


def attach_research_evidence(run_id: str, fact_ids: list[str], calculation_ids: list[str]) -> dict:
    """Freeze existing owned facts/calculations into the run inspector; no arbitrary narrative.

    Attachment does not assert these facts were extracted from the run's web sources.
    Missing/foreign references refuse the whole attachment. Up to ten facts/five calculations.
    """
    return _call('attach', run_id=run_id, fact_ids=fact_ids, calculation_ids=calculation_ids)


def inspect_research_run(run_id: str) -> dict:
    """Read an owned run: frozen sources, calculation evidence, actual recorded activity and limits.

    No network, storage initialization or external assistant reasoning. Missing and foreign
    run IDs return the same refusal. Export the structured result to preserve a review.
    """
    return _call('inspect', run_id=run_id)


def inspect_calculation(calculation_id: str) -> dict:
    """Read an owned calculation with formula/version, raw and normalized inputs and source facts.

    Deterministic checks are separate from unverified extraction/source truth. No network/writes.
    """
    return _call('calculation', calculation_id=calculation_id)


def register_web_tools(decorator):
    names = ('create_research_run', 'search_web', 'fetch_web_source', 'attach_research_evidence',
             'inspect_research_run', 'inspect_calculation')
    return {name: decorator('web_research')(globals()[name]) for name in names}
