"""Deterministic, evidence-backed monitoring of caller-selected thesis rules."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field, field_validator

from quant_brain.core import fact_engine
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, StrictModel, FactContractError, SCALE_FACTORS, parse_decimal


class Rule(StrictModel):
    id: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=500)
    baseline_fact_id: str = Field(min_length=1, max_length=200)
    measure: Literal['value', 'pct_change', 'difference']
    operator: Literal['gte', 'lte']
    threshold: str

    @field_validator('id', 'label', 'baseline_fact_id')
    @classmethod
    def clean(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('must not be blank')
        return value

    @field_validator('threshold', mode='before')
    @classmethod
    def decimal_string(cls, value):
        if not isinstance(value, str):
            raise ValueError('threshold must be a decimal string')
        parse_decimal(value, 'threshold')
        return value.strip()


def _as_of(as_of: datetime) -> None:
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('as_of must be timezone-aware')


def _available(fact: FinancialFact, snapshots: dict[str, SourceSnapshot], as_of: datetime) -> None:
    if fact.available_at is None or fact.available_at > as_of:
        raise ValueError('fact availability cannot be established as of the requested time')
    snapshot = snapshots.get(fact.source_id)
    if snapshot is None or snapshot.id != fact.source_id:
        raise ValueError('source snapshot is missing')
    if snapshot.published_at is not None and snapshot.published_at > as_of:
        raise ValueError('source was published after as_of')
    if fact.period_end > as_of.date():
        raise ValueError('fact period ends after as_of')


def _period(fact: FinancialFact) -> None:
    if fact.period_type == 'instant':
        return
    from quant_brain.core.company_financials import period_class
    if period_class(fact) not in ('annual', 'quarterly', 'ttm'):
        raise ValueError('only annual, quarterly, TTM and instant periods are supported')


def validate_baseline(entity_id: str, rules: list[Rule], facts: dict[str, FinancialFact], snapshots: dict[str, SourceSnapshot], as_of: datetime) -> None:
    _as_of(as_of)
    if len({r.id for r in rules}) != len(rules):
        raise ValueError('rule ids must be unique')
    for rule in rules:
        fact = facts.get(rule.baseline_fact_id)
        if fact is None or fact.id != rule.baseline_fact_id:
            raise ValueError('baseline fact is missing')
        _available(fact, snapshots, as_of)
        if fact.entity_id != entity_id:
            raise ValueError('baseline entity mismatch')
        if fact.value is None:
            raise ValueError('baseline value is missing')
        if fact.basis == 'unspecified':
            raise ValueError('baseline basis is unspecified')
        _period(fact)
        if rule.measure == 'pct_change' and (fact.kind == 'percent' or fact.value <= 0):
            raise ValueError('pct_change requires a positive non-percent baseline')


def _unit(fact: FinancialFact, measure: str) -> str:
    if measure == 'pct_change':
        return 'percent'
    if fact.kind == 'percent':
        return 'percentage_points' if measure == 'difference' else 'percent'
    return {'monetary': f'{fact.currency} ones', 'per_share': f'{fact.currency}/share', 'count': 'count', 'ratio': 'ratio'}[fact.kind]


def _evidence(fact: FinancialFact, snapshots: dict[str, SourceSnapshot]) -> dict:
    return {'fact': fact.model_dump(mode='json'), 'snapshot': snapshots[fact.source_id].model_dump(mode='json')}


def evaluate_rules(entity_id: str, rules: list[Rule], facts: dict[str, FinancialFact], snapshots: dict[str, SourceSnapshot], observations: dict[str, str], as_of: datetime, previous: dict | None = None) -> dict:
    validate_baseline(entity_id, rules, facts, snapshots, as_of)
    prior = {a['id']: a.get('status') for a in (previous or {}).get('assumptions', []) if isinstance(a, dict) and 'id' in a}
    changes = {'new_breaches': [], 'recoveries': [], 'became_unknown': []}
    rows = []
    for rule in rules:
        base = facts[rule.baseline_fact_id]
        observed_id = observations.get(rule.id)
        row = {'id': rule.id, 'label': rule.label, 'status': 'unknown', 'measure': rule.measure, 'operator': rule.operator, 'threshold': rule.threshold, 'value': None, 'unit': _unit(base, rule.measure), 'baseline_fact_id': base.id, 'observed_fact_id': observed_id, 'calculation': None, 'evidence': [_evidence(base, snapshots)], 'reason': None, 'warnings': [], 'previous_status': prior.get(rule.id), 'transition': None}
        try:
            candidate = facts.get(observed_id) if observed_id else None
            if candidate is None or candidate.id != observed_id:
                raise ValueError('observation is missing')
            _available(candidate, snapshots, as_of)
            _period(candidate)
            from quant_brain.core.company_financials import period_class
            if period_class(candidate) != period_class(base):
                raise ValueError('period classes must match')
            if candidate.metric_definition != base.metric_definition:
                raise ValueError('metric definition mismatch')
            rolling = period_class(base) == 'ttm'
            if candidate.period_end <= base.period_end or (not rolling and base.period_type == 'duration' and candidate.period_start <= base.period_end):
                raise ValueError('observation must be newer and non-overlapping')
            if rolling:
                if any(not 350 <= (f.period_end-f.period_start).days+1 <= 371 for f in (base,candidate)):
                    raise ValueError('TTM windows must span approximately twelve months')
                if candidate.value is None or (candidate.entity_id,candidate.metric,candidate.metric_definition,candidate.basis,candidate.kind,candidate.currency,candidate.fiscal_convention) != (base.entity_id,base.metric,base.metric_definition,base.basis,base.kind,base.currency,base.fiscal_convention):
                    raise ValueError('TTM facts are incompatible')
                with localcontext() as ctx:
                    ctx.prec = 80
                    old, new = fact_engine.normalize(base), fact_engine.normalize(candidate)
                    diff = new-old
                    measured = (diff / abs(old) * Decimal(100)) if rule.measure == 'pct_change' else diff
                comparison_data = {'operation':'difference','equation':'new - baseline','value':fact_engine._fmt(diff),'output_unit':_unit(base,'difference'),'checks_passed':['matching_ttm_windows','baseline_fixed','newer_end','available_as_of'],'inputs':[base.id,candidate.id]}
                calculation_data = dict(comparison_data)
                if rule.measure == 'pct_change':
                    calculation_data.update(operation='pct_change',equation='(new - baseline) / abs(baseline) * 100',value=fact_engine._fmt(measured),output_unit='percent')
                calculation_warnings = ['Rolling TTM windows may overlap; comparison uses the fixed baseline.']
            else:
                # Difference validates comparability and returns new minus old.
                comparison = fact_engine.calculate('difference', [candidate, base], as_of=as_of)
                calculation = fact_engine.calculate('pct_change', [base, candidate], as_of=as_of) if rule.measure == 'pct_change' else comparison
                comparison_data = comparison.model_dump(mode='json')
                calculation_data = calculation.model_dump(mode='json')
                calculation_warnings = list(calculation.warnings)
                measured = parse_decimal(calculation.value, bounded=False)
            value = fact_engine.normalize(candidate) if rule.measure == 'value' else measured
            row['value'] = fact_engine._fmt(value)
            if rule.measure == 'value':
                row['calculation'] = {
                    'operation': 'normalize', 'equation': 'raw value × scale factor',
                    'raw_value': str(candidate.value), 'scale': candidate.scale,
                    'scale_factor': str(SCALE_FACTORS[candidate.scale]), 'input_fact_id': candidate.id,
                    'value': row['value'], 'output_unit': row['unit'],
                    'checks_passed': list(comparison_data['checks_passed']) + ['source_available_as_of', 'period_ends_as_of', 'metric_definition_match'],
                    'comparison_calculation': comparison_data,
                }
            else:
                row['calculation'] = calculation_data
            row['warnings'] = calculation_warnings
            row['evidence'].append(_evidence(candidate, snapshots))
            threshold = parse_decimal(rule.threshold)
            met = value >= threshold if rule.operator == 'gte' else value <= threshold
            row['status'] = 'met' if met else 'breached'
        except (ValueError, FactContractError) as exc:
            row['reason'] = str(exc)
        old, new = row['previous_status'], row['status']
        if old is None and new == 'breached':
            row['transition'] = 'initial_breach'
            changes['new_breaches'].append(rule.id)
        elif old is not None and old != new:
            row['transition'] = f'{old}_to_{new}'
            if new == 'breached' and old != 'breached': changes['new_breaches'].append(rule.id)
            if old == 'breached' and new == 'met': changes['recoveries'].append(rule.id)
            if new == 'unknown' and old != 'unknown': changes['became_unknown'].append(rule.id)
        rows.append(row)
    unknown = sum(r['status'] == 'unknown' for r in rows)
    return {'status': 'breached' if any(r['status'] == 'breached' for r in rows) else ('incomplete' if unknown or not rows else 'holding'), 'coverage': {'total': len(rows), 'evaluated': len(rows) - unknown, 'unknown': unknown}, 'assumptions': rows, 'changes': changes, 'warnings': ['Inputs may be unverified.', 'Thresholds are caller-selected and are not a predictive model.']}
