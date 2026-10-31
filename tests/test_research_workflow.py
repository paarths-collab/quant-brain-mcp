"""Persisted schema compatibility and retired workflow boundaries."""
import asyncio

import pytest

from quant_brain.core.report_models import Evidence, ResearchReport
from quant_brain.core.research_runtime import ResearchRetiredError
from quant_brain.core.research_workflow import run_research
from tests.research_report_fixtures import historical_report


# Freeze the historical URN set independently of either active tool catalog.
HISTORICAL_NAMES = (
    'inspect_filing', 'get_quote', 'get_company_profile', 'get_news', 'build_trade_plan', 'scan_watchlist',
    'analyze_momentum', 'analyze_technical_levels', 'analyze_trend', 'analyze_volatility',
    'analyze_volume', 'analyze_statistics', 'generate_optimized_verdict',
    'backtest_macd_momentum', 'backtest_macd_trend_follower', 'backtest_mean_reversion_rsi_bb',
    'backtest_rsi_mean_reversion', 'backtest_sma_crossover', 'backtest_trend_crossover',
    'backtest_volatility_breakout', 'find_sector_stock_pipeline_tool', 'analyze_sector_intelligence_tool',
)


def test_retired_workflow_never_invokes_injected_runtime():
    class Runtime:
        async def run(self, *args):
            pytest.fail('retired workflow executed an injected runtime')
    with pytest.raises(ResearchRetiredError, match='retired'):
        asyncio.run(run_research('Analyze', runtime=Runtime()))


def test_old_imports_are_neutral_schema_aliases():
    from quant_brain.core import research_workflow
    assert research_workflow.ResearchReport is ResearchReport
    assert research_workflow.Evidence is Evidence


@pytest.mark.parametrize('name', HISTORICAL_NAMES)
def test_historical_tool_urns_survive_execution_catalog_retirement(name):
    from quant_brain.core.research_tools import ALLOWED_TOOLS
    assert ALLOWED_TOOLS == ()
    evidence = {**historical_report()['evidence'][0], 'url': f'urn:tool:quant_internal:{name}'}
    assert str(Evidence.model_validate(evidence).url) == evidence['url']


@pytest.mark.parametrize('url', ['urn:tool:quant_internal:start_research', 'urn:tool:quant_internal:unknown', 'file:///private/file', 'javascript:alert(1)'])
def test_unknown_or_unsafe_evidence_identifiers_rejected(url):
    with pytest.raises(ValueError):
        Evidence.model_validate({**historical_report()['evidence'][0], 'url': url})


def test_historical_model_review_provenance_is_preserved():
    payload = historical_report()
    parsed = ResearchReport.model_validate(payload).model_dump(mode='json')
    for key in ('verification_basis', 'run_metadata', 'claim_states', 'verified_claim_ids'):
        assert parsed[key] == payload[key]
    for stored, original in zip(parsed['claims'], payload['claims'], strict=True):
        assert all(stored[key] == value for key, value in original.items())
    assert parsed['evidence'][0]['id'] == 'company_e1'
    assert parsed['evidence'][0]['url'] == 'https://example.com/results'
    assert parsed['verification_basis'] == 'model_review'
    assert parsed['claim_states']['company_c1']['state'] == 'model_reviewed_verified'
    assert parsed['run_metadata'] == payload['run_metadata']


def test_report_stored_before_run_record_fields_still_parses():
    payload = historical_report()
    for key in ('run_metadata', 'claim_states', 'verification_basis'):
        payload.pop(key)
    old = ResearchReport.model_validate(payload)
    assert old.run_metadata == {} and old.claim_states == {}
    assert old.verification_basis == 'model_review'
    assert old.as_of == old.created_at
    assert (old.market, old.currency, old.market_timezone) == ('NSE', 'INR', 'Asia/Kolkata')


@pytest.mark.parametrize('change,message', [
    ({'surprise': 1}, 'Extra inputs'),
    ({'as_of': '2026-01-01T00:00:00'}, 'timezone-aware'),
    ({'verified_claim_ids': ['ghost'], 'claim_states': {}}, 'Unknown verified claim'),
    ({'verified_claim_ids': []}, 'verified_claim_ids'),
    ({'claim_states': {'ghost': {'state': 'unverified'}}}, 'unknown claim'),
])
def test_report_validation_preserves_historical_constraints(change, message):
    with pytest.raises(ValueError, match=message):
        ResearchReport.model_validate({**historical_report(), **change})


def test_failed_retrieval_cannot_be_model_reviewed_verified():
    payload = historical_report()
    payload['claim_states']['company_c1']['evidence_retrieval'] = {'company_e1': 'failed'}
    with pytest.raises(ValueError, match='failed evidence retrieval'):
        ResearchReport.model_validate(payload)


def test_claim_state_evidence_must_be_cited_by_claim():
    payload = historical_report()
    payload['claim_states']['company_c1']['evidence_retrieval']['other'] = 'retrieved'
    with pytest.raises(ValueError, match='does not cite'):
        ResearchReport.model_validate(payload)


def test_claim_states_must_cover_all_claims_when_present():
    payload = historical_report()
    payload['claims'].append({**payload['claims'][0], 'id': 'second'})
    with pytest.raises(ValueError, match='cover every claim'):
        ResearchReport.model_validate(payload)
    payload['claim_states'] = {}
    assert ResearchReport.model_validate(payload).claim_states == {}


@pytest.mark.parametrize('field', ['claims', 'evidence'])
def test_duplicate_identifiers_are_rejected(field):
    payload = historical_report()
    payload[field] *= 2
    with pytest.raises(ValueError, match='Duplicate'):
        ResearchReport.model_validate(payload)


def test_missing_evidence_and_missing_calculation_method_are_rejected():
    payload = historical_report()
    payload['claims'][0]['evidence_ids'] = ['missing']
    payload['claim_states'] = {}
    with pytest.raises(ValueError, match='Unknown evidence'):
        ResearchReport.model_validate(payload)
    payload = historical_report()
    payload['claims'][0]['kind'] = 'calculation'
    with pytest.raises(ValueError, match='reproducible method'):
        ResearchReport.model_validate(payload)


def test_historical_as_of_can_precede_creation():
    parsed = ResearchReport.model_validate({**historical_report(), 'as_of': '2020-01-01T00:00:00Z'})
    assert parsed.as_of.year == 2020


@pytest.mark.parametrize('market,currency', [('US', 'USD'), ('IN', 'INR')])
def test_new_deterministic_reports_supply_market_metadata_explicitly(monkeypatch, market, currency):
    from quant_brain.core import report_models
    from quant_brain.core.filing_service import inspect_filings
    from tests.test_filing_workflow import document, comparison, india_doc, india_comparison, pdf_page
    seen = []
    original = report_models.ResearchReport
    def explicit_report(**kwargs):
        required = {'market', 'currency', 'market_timezone', 'verification_basis'}
        assert required <= kwargs.keys()
        seen.append(kwargs)
        return original(**kwargs)
    monkeypatch.setattr(report_models, 'ResearchReport', explicit_report)
    if market == 'IN':
        monkeypatch.setattr('quant_brain.core.filing_parser._pdf_pages', lambda *_: [pdf_page()])
        docs, comparisons = [india_doc()], [india_comparison()]
    else:
        docs, comparisons = [document()], [comparison()]
    result = inspect_filings(docs, comparisons)
    assert len(seen) == 1
    report = result['report']
    assert (report['market'], report['currency'], report['market_timezone']) == (market, currency, 'UTC')
    assert report['verification_basis'] == 'deterministic_extraction'
    assert report['invocation_count'] == 0 and report['verified_claim_ids'] == []
    assert all(s['state'] == 'source_extracted_calculated' for s in report['claim_states'].values())


def test_deterministic_filing_fact_and_historical_reads_without_model_packages(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    script = r"""
import builtins
import sys
from pathlib import Path
forbidden = {'openai_codex', 'codex_cli_bin', 'langgraph', 'langsmith', 'openai', 'anthropic'}
original_import = builtins.__import__
def guarded_import(name, *args, **kwargs):
    if name.split('.')[0] in forbidden:
        raise AssertionError('deterministic path imported a model package: ' + name)
    return original_import(name, *args, **kwargs)
builtins.__import__ = guarded_import
from quant_brain.core.filing_service import FilingService
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.research_service import ResearchService
from quant_brain.core.research_store import ResearchStore
from tests.test_filing_workflow import document, comparison
path = Path(sys.argv[1]) / 'facts.sqlite3'
result = FilingService(path).analyze('alice', [document()], [comparison()], as_of='2025-03-01T00:00:00Z')
assert result['report']['verification_basis'] == 'deterministic_extraction'
assert result['report']['market'] == 'US' and result['report']['currency'] == 'USD'
facts = FactService(FactStore(path))
assert facts.get_run_evidence('alice', result['job_id'])['report_available'] is True
assert facts.get_fact('alice', result['facts'][0]['id'])['fact']['source_locator']
missing = Path(sys.argv[1]) / 'missing.sqlite3'
assert ResearchService(ResearchStore(missing)).status('alice', 'missing') == {'error': 'Research job not found'}
assert not missing.exists()
assert not forbidden.intersection(name.split('.')[0] for name in sys.modules)
"""
    repository = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, '-c', script, str(tmp_path)], cwd=repository,
                            env={**os.environ, 'PYTHONPATH': str(repository / 'src')},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
