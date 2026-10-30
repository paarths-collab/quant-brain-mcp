"""Deterministic calculations over typed financial facts: Decimal only, no I/O, no clocks.

The model may request an approved operation over fact ids; this module performs it or
refuses with a typed FactContractError. It never converts a refusal into prose or a guess.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from decimal import Context, Decimal, DecimalException, DivisionByZero, InvalidOperation, Overflow, ROUND_DOWN, ROUND_HALF_EVEN
from typing import Iterable, Literal

from quant_brain.core.financial_facts import (
    EQUATION_VERSION,
    SCALE_FACTORS,
    BasisMismatch,
    Calculation,
    ConversionPolicy,
    EntityMismatch,
    FinancialFact,
    FxRequired,
    InsufficientEvidence,
    NotAvailableAsOf,
    PeriodMismatch,
    UnitMismatch,
)

APPROVED_OPERATIONS: tuple[str, ...] = ("ratio", "difference", "pct_change")
PeriodRule = Literal["identical", "sequential"]

# Day-count ranges (inclusive) treated as one duration class; others fall back to +/-1 day.
_DURATION_CLASSES: tuple[tuple[str, int, int], ...] = (
    ("point_in_time", 1, 1),
    ("month", 28, 31),
    ("quarter", 89, 92),
    ("half_year", 181, 184),
    ("year", 365, 366),
)


# Operands carry at most 30 significant digits and FX products at most 60, so 80 digits keep
# add/subtract/multiply exact; only division results are rounded (to this precision).
PRECISION = 80


def _ctx() -> Context:
    return Context(prec=PRECISION, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, DivisionByZero, Overflow])


def _fmt(value: Decimal, ctx: Context | None = None) -> str:
    """Plain decimal string (no exponent, no negative zero)."""
    if value == 0:
        return "0"
    return format(value.normalize(ctx or _ctx()), "f")


def normalize(fact: FinancialFact) -> Decimal:
    """Value expressed in ones (value * scale factor)."""
    if fact.value is None:
        raise InsufficientEvidence(
            f"fact {fact.id} has no value",
            {"fact_ids": [fact.id], "missing_reasons": {fact.id: fact.missing_reason}},
        )
    try:
        return _ctx().multiply(fact.value, SCALE_FACTORS[fact.scale])
    except DecimalException as exc:
        raise _arithmetic_error(exc, [fact]) from exc


def _arithmetic_error(exc: DecimalException, facts: list[FinancialFact]) -> InsufficientEvidence:
    return InsufficientEvidence(
        f"decimal arithmetic failed ({type(exc).__name__})",
        {"fact_ids": [f.id for f in facts], "decimal_error": type(exc).__name__},
    )


def _duration_days(fact: FinancialFact) -> int:
    return (fact.period_end - fact.period_start).days + 1


def _duration_comparable(a: int, b: int) -> bool:
    for _, low, high in _DURATION_CLASSES:
        if low <= a <= high or low <= b <= high:
            return (low <= a <= high) and (low <= b <= high)
    return abs(a - b) <= 1


def _iso(value: date | datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _echo(fact: FinancialFact, normalized: Decimal, ctx: Context, conversion: dict | None) -> dict[str, str | None]:
    row: dict[str, str | None] = {
        "fact_id": fact.id,
        "entity_id": fact.entity_id,
        "metric": fact.metric,
        "raw_value": fact.raw_value,
        "raw_unit": fact.raw_unit,
        "scale": fact.scale,
        "kind": fact.kind,
        "currency": fact.currency,
        "period_start": _iso(fact.period_start),
        "period_end": _iso(fact.period_end),
        "period_type": fact.period_type,
        "fiscal_year": str(fact.fiscal_year) if fact.fiscal_year is not None else None,
        "basis": fact.basis,
        "source_id": fact.source_id,
        "source_locator": fact.source_locator,
        "normalized_value": _fmt(normalized, ctx),
    }
    if conversion:
        row["fx_rate"] = conversion["rate"]
        row["converted_currency"] = conversion["to"]
        row["converted_value"] = conversion["value"]
    return row


def _calculation_id(
    operation: str,
    facts: list[FinancialFact],
    normalized: list[Decimal],
    policy: ConversionPolicy | None,
    as_of: datetime | None,
) -> str:
    payload = {
        "operation": operation,
        "equation_version": EQUATION_VERSION,
        "inputs": [
            [
                f.id, f.entity_id, f.metric, f.kind, f.scale, f.currency,
                f.raw_value, f.raw_unit, _fmt(f.value) if f.value is not None else None, _fmt(n),
                _iso(f.period_start), _iso(f.period_end), f.period_type, f.fiscal_convention, f.fiscal_year, f.basis,
            ]
            for f, n in zip(facts, normalized)
        ],
        "policy": None
        if policy is None
        else {
            "fx_rates": sorted((k, _fmt(v)) for k, v in policy.fx_rates.items()),
            "fx_rate_source": policy.fx_rate_source,
            "fx_rate_as_of": _iso(policy.fx_rate_as_of.astimezone(timezone.utc)) if policy.fx_rate_as_of else None,
        },
        "as_of": _iso(as_of.astimezone(timezone.utc)) if as_of else None,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _check_as_of(facts: list[FinancialFact], as_of: datetime) -> None:
    unknown = [f.id for f in facts if f.available_at is None]
    late = [f.id for f in facts if f.available_at is not None and f.available_at > as_of]
    if unknown or late:
        raise NotAvailableAsOf(
            "facts cannot be shown to be publicly available as of the requested time",
            {
                "as_of": as_of,
                "fact_ids": unknown + late,
                "available_at_unknown": unknown,
                "available_after_as_of": late,
            },
        )


def _check_kinds(operation: str, a: FinancialFact, b: FinancialFact) -> None:
    ids = [a.id, b.id]
    if a.kind != b.kind:
        raise UnitMismatch(
            f"{operation} requires operands of the same kind, got {a.kind} and {b.kind}",
            {"fact_ids": ids, "kinds": [a.kind, b.kind]},
        )
    if operation == "pct_change" and a.kind == "percent":
        raise UnitMismatch(
            "pct_change of a percent fact is ambiguous; use difference for percentage points",
            {"fact_ids": ids, "kinds": [a.kind, b.kind]},
        )


def _convert_currency(
    a: FinancialFact,
    b: FinancialFact,
    na: Decimal,
    nb: Decimal,
    policy: ConversionPolicy | None,
    as_of: datetime | None,
    ctx: Context,
    warnings: list[str],
) -> tuple[Decimal, Decimal, str | None, dict[str, dict]]:
    """Return operands in one currency; convert only with an explicit policy rate."""
    if a.kind not in ("monetary", "per_share") or a.currency == b.currency:
        return na, nb, a.currency, {}
    ca, cb = a.currency or "", b.currency or ""
    rates = policy.fx_rates if policy else {}
    if f"{cb}->{ca}" in rates:  # convert b into a's currency
        key, target, source = f"{cb}->{ca}", b, ca
    elif f"{ca}->{cb}" in rates:  # convert a into b's currency
        key, target, source = f"{ca}->{cb}", a, cb
    else:
        raise FxRequired(
            f"operands are in {ca} and {cb}; an explicit conversion rate is required",
            {"fact_ids": [a.id, b.id], "currencies": [ca, cb], "required_pairs": [f"{cb}->{ca}", f"{ca}->{cb}"]},
        )
    assert policy is not None and policy.fx_rate_as_of is not None
    if as_of is not None and policy.fx_rate_as_of > as_of:
        raise NotAvailableAsOf(
            "the supplied FX rate is dated after the requested as_of",
            {"as_of": as_of, "fx_rate_as_of": policy.fx_rate_as_of, "pair": key, "fact_ids": [a.id, b.id]},
        )
    rate = policy.fx_rates[key]
    if target is b:
        nb_new = ctx.multiply(nb, rate)
        conv = {b.id: {"rate": _fmt(rate, ctx), "to": source, "value": _fmt(nb_new, ctx)}}
        out = (na, nb_new)
    else:
        na_new = ctx.multiply(na, rate)
        conv = {a.id: {"rate": _fmt(rate, ctx), "to": source, "value": _fmt(na_new, ctx)}}
        out = (na_new, nb)
    warnings.append(
        f"converted {key} at {_fmt(rate, ctx)} (source: {policy.fx_rate_source}, "
        f"as of {policy.fx_rate_as_of.isoformat()})"
    )
    return out[0], out[1], source, conv


def _check_basis(a: FinancialFact, b: FinancialFact) -> None:
    if "unspecified" in (a.basis, b.basis):
        raise BasisMismatch(
            "basis is unspecified on at least one operand; refusing to guess",
            {"fact_ids": [a.id, b.id], "bases": [a.basis, b.basis]},
        )
    if a.basis != b.basis:
        raise BasisMismatch(
            f"basis mismatch: {a.basis} vs {b.basis}; no silent reconciliation",
            {"fact_ids": [a.id, b.id], "bases": [a.basis, b.basis]},
        )


def _check_period(a: FinancialFact, b: FinancialFact, rule: PeriodRule, ordered: bool, warnings: list[str]) -> str:
    ids = [a.id, b.id]
    if a.period_type != b.period_type:
        raise PeriodMismatch("instant and duration facts cannot be combined without an explicit averaging policy", {"fact_ids": ids})
    pa, pb = (a.period_start, a.period_end), (b.period_start, b.period_end)
    if rule == "identical":
        if pa != pb:
            raise PeriodMismatch(
                "operands must cover the identical period",
                {"fact_ids": ids, "periods": [[_iso(d) for d in pa], [_iso(d) for d in pb]]},
            )
        return "period_identical"
    if a.metric != b.metric:
        raise PeriodMismatch("period comparison requires the same metric", {"fact_ids": ids, "metrics": [a.metric, b.metric]})
    if a.fiscal_convention != b.fiscal_convention:
        raise PeriodMismatch(
            "period comparison requires the same fiscal convention",
            {"fact_ids": ids, "fiscal_conventions": [a.fiscal_convention, b.fiscal_convention]},
        )
    if a.period_type == "instant":
        if a.period_end == b.period_end or (ordered and a.period_end > b.period_end):
            raise PeriodMismatch("instant comparisons require distinct dates, old before new", {"fact_ids": ids})
        return "period_instant_sequential"
    days = (_duration_days(a), _duration_days(b))
    if not (_duration_comparable(*days) or (a.fiscal_convention == "52_53_week" and all(d in {364, 371} for d in days))):
        raise PeriodMismatch("periods have different duration classes", {"fact_ids": ids, "duration_days": list(days)})
    in_order = a.period_end < b.period_start
    if not (in_order or (not ordered and b.period_end < a.period_start)):
        raise PeriodMismatch(
            "periods must be non-overlapping" + (" and ordered (old before new)" if ordered else ""),
            {"fact_ids": ids, "periods": [[_iso(d) for d in pa], [_iso(d) for d in pb]]},
        )
    if a.fiscal_convention == "52_53_week" and days[0] != days[1]:
        warnings.append("52-week and 53-week fiscal years compared; percentage change is not week-normalized")
    if a.fiscal_convention is None:  # both are None here: equality was checked above
        warnings.append("fiscal convention unspecified for both periods")
    first, second = (a, b) if in_order else (b, a)
    gap = (second.period_start - first.period_end).days
    if gap > 1:
        warnings.append(f"compared periods are not adjacent (gap of {gap} days between old end and new start)")
    return "period_sequential"


def _compute_raw(
    operation: str,
    facts: list[FinancialFact],
    *,
    as_of: datetime | None,
    policy: ConversionPolicy | None,
    allow_cross_entity: bool,
    period_rule: PeriodRule,
) -> Calculation:
    if operation not in APPROVED_OPERATIONS:
        raise ValueError(f"unknown operation {operation!r}; approved operations: {', '.join(APPROVED_OPERATIONS)}")
    if len(facts) != 2:
        raise ValueError(f"{operation} takes exactly 2 facts, got {len(facts)}")
    if as_of is not None and (as_of.tzinfo is None or as_of.utcoffset() is None):
        raise ValueError("as_of must be a timezone-aware datetime")
    if facts[0].id == facts[1].id:
        raise ValueError(f"fact id {facts[0].id!r} supplied twice; each operand must be a distinct fact")
    a, b = facts
    ctx = _ctx()
    checks: list[str] = []
    warnings: list[str] = []

    # 1. availability as of the requested time first (aware datetimes only), so a fact that was
    # not yet public can never leak its value-dependent details (missing, zero) through a refusal.
    if as_of is not None:
        _check_as_of(facts, as_of)
        checks.append("available_as_of")
    else:
        for f in facts:
            if f.available_at is None:
                warnings.append(f"input fact {f.id} has no available_at; availability not checked")

    # 2. missing values and zero denominators
    missing = [f for f in facts if f.value is None]
    if missing:
        raise InsufficientEvidence(
            "required fact values are missing",
            {"fact_ids": [f.id for f in missing], "missing_reasons": {f.id: f.missing_reason for f in missing}},
        )
    checks.append("values_present")
    if operation in ("ratio", "pct_change"):
        denominator = b if operation == "ratio" else a
        if denominator.value == 0:
            raise InsufficientEvidence("denominator is zero", {"fact_ids": [denominator.id], "operation": operation})
        checks.append("denominator_nonzero")

    # 3. kind compatibility
    _check_kinds(operation, a, b)
    checks.append("kind_compatible")

    # 4. entity
    if a.entity_id != b.entity_id:
        if not allow_cross_entity:
            raise EntityMismatch(
                "operands belong to different entities",
                {"fact_ids": [a.id, b.id], "entity_ids": [a.entity_id, b.entity_id]},
            )
        warnings.append(f"cross-entity calculation: {a.entity_id} vs {b.entity_id}")
        checks.append("cross_entity_allowed")
    else:
        checks.append("entity_match")

    # 5. currency (explicit policy rate only)
    na, nb = normalize(a), normalize(b)
    na, nb, currency, conversions = _convert_currency(a, b, na, nb, policy, as_of, ctx, warnings)
    checks.append("currency_converted_explicit" if conversions else "currency_compatible")

    # 6. basis
    _check_basis(a, b)
    checks.append("basis_match")

    # 7. period
    checks.append(_check_period(a, b, period_rule, operation == "pct_change", warnings))

    for f in facts:
        if f.extraction_status == "unverified":
            warnings.append(f"input fact {f.id} extraction_status is unverified")

    if operation == "ratio":
        result, unit = ctx.divide(na, nb), "ratio"
    elif operation == "pct_change":  # facts = [old, new]
        result = ctx.multiply(ctx.divide(ctx.subtract(nb, na), ctx.abs(na)), Decimal(100))
        unit = "percent"
    else:
        result = ctx.subtract(na, nb)
        unit = {"monetary": f"{currency} ones", "per_share": f"{currency}/share", "count": "count", "percent": "percentage_points", "ratio": "ratio"}[a.kind]

    return Calculation(
        id=_calculation_id(operation, facts, [normalize(a), normalize(b)], policy, as_of),
        operation=operation,
        equation_version=EQUATION_VERSION,
        inputs=[_echo(f, n, ctx, conversions.get(f.id)) for f, n in ((a, normalize(a)), (b, normalize(b)))],
        value=_fmt(result, ctx),
        output_unit=unit,
        checks_passed=checks,
        warnings=warnings,
        as_of=as_of,
        conversion_policy=policy,
    )


def _compute(operation: str, facts: list[FinancialFact], **kwargs) -> Calculation:
    try:
        return _compute_raw(operation, facts, **kwargs)
    except DecimalException as exc:  # defensive: bounded inputs should never reach this
        raise _arithmetic_error(exc, facts) from exc


def calculate(
    operation: str,
    facts: list[FinancialFact],
    *,
    as_of: datetime | None = None,
    policy: ConversionPolicy | None = None,
    allow_cross_entity: bool = False,
    same_period: bool = False,
) -> Calculation:
    """Run an approved operation over exactly two facts.

    ratio:      facts[0] / facts[1], identical periods required.
    pct_change: facts = [old, new], (new - old) / |old| * 100, ordered non-overlapping periods.
    difference: facts[0] - facts[1]. Different metrics need identical periods; the same metric
                is a period comparison (ordered, non-overlapping) unless same_period=True.
    """
    facts = list(facts)
    if operation == "ratio":
        rule: PeriodRule = "identical"
    elif operation == "pct_change":
        rule = "sequential"
    elif operation == "difference":
        same_metric = len(facts) == 2 and facts[0].metric == facts[1].metric
        rule = "sequential" if same_metric and not same_period else "identical"
    else:
        rule = "identical"  # _compute raises the ValueError listing approved operations
    return _compute(operation, facts, as_of=as_of, policy=policy, allow_cross_entity=allow_cross_entity, period_rule=rule)


def compare_periods(
    old_fact: FinancialFact,
    new_fact: FinancialFact,
    *,
    as_of: datetime | None = None,
    policy: ConversionPolicy | None = None,
    allow_cross_entity: bool = False,
) -> dict[str, Calculation]:
    """pct_change and difference (new - old) between two comparable, ordered periods."""
    kwargs = dict(as_of=as_of, policy=policy, allow_cross_entity=allow_cross_entity, period_rule="sequential")
    return {
        "pct_change": _compute("pct_change", [old_fact, new_fact], **kwargs),
        "difference": _compute("difference", [new_fact, old_fact], **kwargs),
    }


def fact_coverage(facts: Iterable[FinancialFact]) -> dict:
    """Share of facts carrying a value; a confirmed zero is present, empty input is unknown."""
    items = list(facts)
    ids = [f.id for f in items]
    if len(set(ids)) != len(ids):
        raise ValueError("fact ids must be unique for coverage")
    with_value = sum(1 for f in items if f.value is not None)
    total = len(items)
    coverage: str | None = None
    if total:
        ratio = _ctx().divide(Decimal(with_value), Decimal(total)).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
        coverage = _fmt(ratio)
    return {
        "total": total,
        "with_value": with_value,
        "missing": total - with_value,
        "coverage": coverage,
        "missing_reasons": {f.id: f.missing_reason for f in items if f.value is None},
    }
