from datetime import date, datetime, timezone
import json

import pytest
from pydantic import ValidationError

from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot
from quant_brain.core.thesis_engine import Rule, evaluate_rules, validate_baseline

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
SNAP = SourceSnapshot(id='s', provider='fixture', retrieved_at=NOW)


def fact(id, year, value='100', **kw):
    data = dict(id=id, entity_id='E', metric='revenue', value=value, scale='crore', kind='monetary', currency='INR', raw_value=value, raw_unit='crore', period_start=date(year, 4, 1), period_end=date(year + 1, 3, 31), basis='consolidated', fiscal_convention='FY', available_at=datetime(year + 1, 5, 1, tzinfo=timezone.utc), source_id='s', source_locator='p1')
    data.update(kw)
    return FinancialFact(**data)


def rule(**kw):
    return Rule(**(dict(id='r', label='Revenue', baseline_fact_id='old', measure='value', operator='gte', threshold='1000000000') | kw))


def run(old, new, r=None, previous=None, now=NOW):
    return evaluate_rules('E', [r or rule()], {f.id: f for f in [old, new]}, {'s': SNAP}, {'r': new.id}, now, previous)


def test_scaling_and_transitions():
    old = fact('old', 2023)
    new = fact('new', 2024, '900', scale='million', raw_unit='million')
    result = run(old, new)
    assert result['status'] == 'breached'
    assert result['assumptions'][0]['value'] == '900000000'
    recovered = run(old, fact('new', 2024, '110'), previous=result)
    assert recovered['changes']['recoveries'] == ['r']
    breached = run(old, new, previous=recovered)
    assert breached['changes']['new_breaches'] == ['r']


def test_margin_difference_in_percentage_points():
    old = fact('old', 2023, '20', metric='margin', kind='percent', currency=None, scale='ones', raw_unit='%')
    new = fact('new', 2024, '17', metric='margin', kind='percent', currency=None, scale='ones', raw_unit='%')
    result = run(old, new, rule(measure='difference', threshold='-2'))
    assert result['assumptions'][0]['value'] == '-3'
    assert result['assumptions'][0]['unit'] == 'percentage_points'
    assert result['status'] == 'breached'


def test_future_and_missing_observations_are_unknown_without_payload():
    old = fact('old', 2023)
    new = fact('new', 2024, '999', available_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
    result = run(old, new)
    assert result['status'] == 'incomplete'
    assert '999' not in json.dumps(result)
    missing = evaluate_rules('E', [rule()], {'old': old}, {'s': SNAP}, {}, NOW)
    assert missing['coverage']['unknown'] == 1


@pytest.mark.parametrize('change', [dict(entity_id='other'), dict(basis='standalone'), dict(currency='USD'), dict(metric='other'), dict(metric_definition='other'), dict(period_start=date(2023, 4, 1), period_end=date(2024, 3, 31))])
def test_incompatible_observations_are_unknown(change):
    result = run(fact('old', 2023), fact('new', 2024, **change))
    assert result['assumptions'][0]['status'] == 'unknown'
    assert len(result['assumptions'][0]['evidence']) == 1


def test_baseline_and_threshold_refusals():
    for threshold in [1.2, 'NaN', '1e100', '']:
        with pytest.raises(ValidationError):
            rule(threshold=threshold)
    with pytest.raises(ValueError):
        validate_baseline('E', [rule(measure='pct_change')], {'old': fact('old', 2023, '-1')}, {'s': SNAP}, NOW)
    with pytest.raises(ValueError):
        validate_baseline('E', [rule()], {'old': fact('old', 2023, period_start=date(2024, 2, 1))}, {'s': SNAP}, NOW)


def test_calculation_matches_value_and_initial_breach():
    old = fact('old', 2023)
    new = fact('new', 2024, '900', scale='million', raw_unit='million')
    result = run(old, new)
    row = result['assumptions'][0]
    assert row['calculation']['value'] == row['value'] == '900000000'
    assert row['calculation']['output_unit'] == row['unit']
    assert row['calculation']['scale_factor'] == '1000000'
    assert row['transition'] == 'initial_breach'
    assert result['changes']['new_breaches'] == ['r']
    for measure, expected in [('difference', '-100000000'), ('pct_change', '-10')]:
        row = run(old, new, rule(measure=measure, threshold='0'))['assumptions'][0]
        assert row['calculation']['value'] == row['value'] == expected


def test_baseline_unavailable_or_missing_source_refused():
    old = fact('old', 2023, available_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
    with pytest.raises(ValueError):
        validate_baseline('E', [rule()], {'old': old}, {'s': SNAP}, NOW)
    with pytest.raises(ValueError):
        validate_baseline('E', [rule()], {'old': fact('old', 2023)}, {}, NOW)


def test_future_source_publication_does_not_leak_observation():
    old = fact('old', 2023)
    new = fact('new', 2024, '987654', source_id='future')
    future = SourceSnapshot(id='future', provider='fixture', retrieved_at=NOW, published_at=datetime(2027, 1, 1, tzinfo=timezone.utc))
    result = evaluate_rules('E', [rule()], {'old': old, 'new': new}, {'s': SNAP, 'future': future}, {'r': 'new'}, NOW)
    assert result['assumptions'][0]['status'] == 'unknown'
    assert '987654' not in json.dumps(result)


def test_rolling_ttm_overlapping_window():
    old = fact('old', 2023, fiscal_convention='TTM:FY')
    new = fact('new', 2023, '110', period_start=date(2023, 7, 1), period_end=date(2024, 6, 30), fiscal_convention='TTM:FY')
    result = run(old, new, rule(measure='pct_change', threshold='10'))
    assert result['status'] == 'holding'
    assert result['assumptions'][0]['value'] == '10'
    assert 'overlap' in result['assumptions'][0]['warnings'][0]
