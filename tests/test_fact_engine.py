"""Synthetic-fixture tests for the deterministic financial-fact layer (no I/O)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
import copy
from decimal import Decimal

import pytest
from pydantic import ValidationError

from quant_brain.core.fact_engine import APPROVED_OPERATIONS, calculate, compare_periods, fact_coverage, normalize
from quant_brain.core.financial_facts import (
    ERROR_CODES,
    BasisMismatch,
    Calculation,
    ConversionPolicy,
    EntityMismatch,
    FactContractError,
    FinancialFact,
    FxRequired,
    InsufficientEvidence,
    NotAvailableAsOf,
    PeriodMismatch,
    ProviderAuthFailed,
    ProviderRateLimited,
    ProviderUnavailable,
    SourceSnapshot,
    UnitMismatch,
)

UTC = timezone.utc
FY25 = (date(2024, 4, 1), date(2025, 3, 31))  # 365 days
FY24 = (date(2023, 4, 1), date(2024, 3, 31))  # 366 days (leap year)


def make(fid: str = "f1", **kw) -> FinancialFact:
    value = kw.pop("value", "100")
    base = dict(
        id=fid,
        entity_id="TCS.NS",
        metric="revenue_from_operations",
        value=value,
        scale="crore",
        kind="monetary",
        currency="INR",
        raw_value=kw.pop("raw_value", None) or ("" if value is None else str(value)),
        raw_unit="₹ crore",
        period_start=FY25[0],
        period_end=FY25[1],
        fiscal_convention="FY Apr-Mar",
        basis="consolidated",
        available_at=datetime(2025, 5, 20, tzinfo=UTC),
        source_id="src-1",
        source_locator="p.12 table 3 row 1",
    )
    if value is None:
        base["missing_reason"] = "not reported in filing"
    base.update(kw)
    return FinancialFact(**base)


def refused(exc: FactContractError, code: str) -> None:
    assert exc.code == code
    assert json.dumps(exc.to_dict())
    assert exc.to_dict()["code"] == code


# ---- acceptance cases -------------------------------------------------------


def test_crore_over_lakh_converts_scale_and_keeps_original_units_visible():
    a = make("a", value="100", scale="crore", raw_unit="₹ crore")
    b = make("b", value="20000", scale="lakh", raw_unit="₹ lakh")
    result = calculate("ratio", [a, b])
    assert Decimal(result.value) == Decimal("0.5")  # raw ratio would be 0.005
    assert result.output_unit == "ratio"
    assert (result.inputs[0]["raw_value"], result.inputs[0]["raw_unit"]) == ("100", "₹ crore")
    assert (result.inputs[1]["raw_value"], result.inputs[1]["raw_unit"]) == ("20000", "₹ lakh")
    assert result.inputs[0]["normalized_value"] == "1000000000"
    assert result.inputs[1]["normalized_value"] == "2000000000"
    assert result.inputs[0]["scale"] == "crore" and result.inputs[1]["scale"] == "lakh"


def test_standalone_vs_consolidated_is_refused():
    with pytest.raises(BasisMismatch) as ei:
        calculate("ratio", [make("a", basis="standalone"), make("b", basis="consolidated")])
    refused(ei.value, "basis_mismatch")
    assert ei.value.details["fact_ids"] == ["a", "b"]
    with pytest.raises(BasisMismatch) as ei:
        calculate("ratio", [make("a", basis="unspecified"), make("b", basis="unspecified")])
    refused(ei.value, "basis_mismatch")
    with pytest.raises(BasisMismatch):
        calculate("ratio", [make("a", basis="not_applicable"), make("b", basis="consolidated")])
    # not_applicable on both sides is allowed
    ok = calculate("ratio", [make("a", basis="not_applicable"), make("b", basis="not_applicable")])
    assert "basis_match" in ok.checks_passed


def test_filing_published_after_as_of_is_excluded_even_if_period_predates_it():
    late = make("late", available_at=datetime(2025, 5, 20, tzinfo=UTC))  # FY ended 2025-03-31
    ok = make("ok", available_at=datetime(2025, 4, 1, tzinfo=UTC))
    as_of = datetime(2025, 4, 30, tzinfo=UTC)
    with pytest.raises(NotAvailableAsOf) as ei:
        calculate("ratio", [ok, late], as_of=as_of)
    refused(ei.value, "not_available_as_of")
    assert ei.value.details["available_after_as_of"] == ["late"]
    # unknown availability cannot be proven when as_of is requested
    with pytest.raises(NotAvailableAsOf) as ei:
        calculate("ratio", [ok, make("unk", available_at=None)], as_of=as_of)
    refused(ei.value, "not_available_as_of")
    assert ei.value.details["available_at_unknown"] == ["unk"]
    # without as_of there is no refusal, only a warning
    res = calculate("ratio", [ok, make("unk", available_at=None)])
    assert any("unk" in w and "available_at" in w for w in res.warnings)


def test_as_of_compares_datetimes_not_strings():
    ist = timezone(timedelta(hours=5, minutes=30))
    # 2025-05-20 00:30 IST is 2025-05-19 19:00 UTC; string order would call it later than as_of.
    f = make("f", available_at=datetime(2025, 5, 20, 0, 30, tzinfo=ist))
    g = make("g", available_at=datetime(2025, 5, 19, tzinfo=UTC))
    res = calculate("ratio", [f, g], as_of=datetime(2025, 5, 19, 20, 0, tzinfo=UTC))
    assert "available_as_of" in res.checks_passed
    with pytest.raises(ValueError):
        calculate("ratio", [f, g], as_of=datetime(2025, 5, 19, 20, 0))  # naive as_of


def test_confirmed_zero_stays_zero_and_missing_reduces_coverage():
    zero = make("zero", value="0", raw_value="0")
    assert zero.value == Decimal("0") and zero.missing_reason is None
    assert normalize(zero) == Decimal("0")
    missing = make("gone", value=None)
    cov = fact_coverage([zero, make("two", value="5"), missing])
    assert cov["total"] == 3 and cov["with_value"] == 2 and cov["missing"] == 1
    assert Decimal(cov["coverage"]) < 1 and cov["coverage"] == "0.666666"
    assert cov["missing_reasons"] == {"gone": "not reported in filing"}
    assert fact_coverage([zero])["coverage"] == "1"
    assert fact_coverage([missing])["coverage"] == "0"
    empty = fact_coverage([])
    assert empty["coverage"] is None and empty["total"] == 0 and empty["missing_reasons"] == {}
    # a zero numerator is a real, computable value
    assert calculate("ratio", [zero, make("d", value="5")]).value == "0"
    with pytest.raises(ValueError):
        fact_coverage([zero, zero])


# ---- refusals ---------------------------------------------------------------


def test_period_mismatch_quarter_vs_year_ratio():
    q = make("q", period_start=date(2025, 1, 1), period_end=date(2025, 3, 31))
    with pytest.raises(PeriodMismatch) as ei:
        calculate("ratio", [q, make("y")])
    refused(ei.value, "period_mismatch")


def test_period_mismatch_pct_change_across_non_comparable_durations():
    q = make("q", period_start=date(2025, 4, 1), period_end=date(2025, 6, 30))
    y = make("y", period_start=date(2022, 4, 1), period_end=date(2023, 3, 31))
    with pytest.raises(PeriodMismatch) as ei:
        calculate("pct_change", [y, q])
    refused(ei.value, "period_mismatch")
    assert ei.value.details["duration_days"] == [365, 91]


def test_period_mismatch_overlapping_reordered_metric_and_convention():
    old = make("old", period_start=date(2023, 4, 1), period_end=date(2024, 3, 31))
    overlap = make("overlap", period_start=date(2023, 10, 1), period_end=date(2024, 9, 30))
    with pytest.raises(PeriodMismatch) as ei:
        calculate("pct_change", [old, overlap])
    refused(ei.value, "period_mismatch")
    new = make("new")
    with pytest.raises(PeriodMismatch):  # operands must be [old, new]
        calculate("pct_change", [new, old])
    with pytest.raises(PeriodMismatch):
        calculate("pct_change", [make("o", metric="net_profit", **dict(zip(("period_start", "period_end"), FY24))), new])
    with pytest.raises(PeriodMismatch):
        calculate("pct_change", [make("o", fiscal_convention="CY Jan-Dec", **dict(zip(("period_start", "period_end"), FY24))), new])
    with pytest.raises(PeriodMismatch):
        compare_periods(new, make("new2"))  # identical period is not a comparison
    with pytest.raises(ValueError, match="supplied twice"):
        compare_periods(new, new)


def test_fy_365_vs_366_days_and_adjacent_quarters_accepted():
    fy24 = make("fy24", value="100", **dict(zip(("period_start", "period_end"), FY24)))
    fy25 = make("fy25", value="110")
    assert calculate("pct_change", [fy24, fy25]).value == "10"
    q3 = make("q3", period_start=date(2024, 10, 1), period_end=date(2024, 12, 31))  # 92 days
    q4 = make("q4", period_start=date(2025, 1, 1), period_end=date(2025, 3, 31))  # 90 days
    assert "period_sequential" in calculate("pct_change", [q3, q4]).checks_passed


def test_fx_required_for_usd_vs_inr_and_success_with_explicit_policy():
    usd = make("usd", value="1", scale="million", currency="USD", raw_unit="$ million")
    inr = make("inr", value="100", scale="crore")
    with pytest.raises(FxRequired) as ei:
        calculate("ratio", [usd, inr])
    refused(ei.value, "fx_required")
    assert ei.value.details["currencies"] == ["USD", "INR"]
    policy = ConversionPolicy(
        fx_rates={"USD->INR": "83.5"},
        fx_rate_source="synthetic-fx-table",
        fx_rate_as_of=datetime(2025, 3, 31, tzinfo=UTC),
    )
    res = calculate("ratio", [usd, inr], policy=policy)
    assert Decimal(res.value) == Decimal("83500000") / Decimal("1000000000")
    assert res.conversion_policy is not None and res.conversion_policy.fx_rate_source == "synthetic-fx-table"
    assert res.inputs[0]["fx_rate"] == "83.5" and res.inputs[0]["converted_currency"] == "INR"
    assert res.inputs[0]["currency"] == "USD" and res.inputs[0]["raw_unit"] == "$ million"
    assert any("USD->INR" in w and "synthetic-fx-table" in w and "2025-03-31" in w for w in res.warnings)
    diff = calculate("difference", [inr, usd], policy=policy, same_period=True)  # converts the second operand
    assert diff.output_unit == "INR ones" and diff.value == "916500000"
    # a rate dated after as_of is look-ahead and refused
    late_policy = ConversionPolicy(
        fx_rates={"USD->INR": "83.5"}, fx_rate_source="synthetic", fx_rate_as_of=datetime(2025, 6, 15, tzinfo=UTC)
    )
    with pytest.raises(NotAvailableAsOf) as ei:
        calculate("ratio", [usd, inr], policy=late_policy, as_of=datetime(2025, 6, 1, tzinfo=UTC))
    refused(ei.value, "not_available_as_of")
    assert "available_as_of" in calculate("ratio", [usd, inr], policy=policy, as_of=datetime(2025, 6, 1, tzinfo=UTC)).checks_passed
    # only the reverse pair supplied: no inversion is guessed for a third pair
    with pytest.raises(FxRequired):
        calculate("ratio", [usd, make("eur", currency="EUR")], policy=policy)
    # same-currency ratio needs no FX at all
    assert calculate("ratio", [inr, make("inr2", value="100")]).conversion_policy is None


def test_entity_mismatch():
    a, b = make("a"), make("b", entity_id="INFY.NS")
    with pytest.raises(EntityMismatch) as ei:
        calculate("ratio", [a, b])
    refused(ei.value, "entity_mismatch")
    res = calculate("ratio", [a, b], allow_cross_entity=True)
    assert any("cross-entity" in w for w in res.warnings)


def test_unit_mismatch():
    money, pct = make("m"), make("p", kind="percent", currency=None, scale="ones", raw_unit="%")
    count = make("c", kind="count", currency=None, scale="ones", raw_unit="shares")
    for op, args in (("ratio", [money, count]), ("difference", [money, pct])):
        with pytest.raises(UnitMismatch) as ei:
            calculate(op, args, same_period=True)
        refused(ei.value, "unit_mismatch")
        assert ei.value.details["fact_ids"] == [args[0].id, args[1].id]
    with pytest.raises(UnitMismatch):
        calculate("pct_change", [pct, make("p2", kind="percent", currency=None, scale="ones", raw_unit="%",
                                           **dict(zip(("period_start", "period_end"), FY24)))])
    # percentage-point difference of two percent facts is fine
    old = make("po", value="20", kind="percent", currency=None, scale="ones", raw_unit="%",
               **dict(zip(("period_start", "period_end"), FY24)))
    new = make("pn", value="25", kind="percent", currency=None, scale="ones", raw_unit="%")
    res = calculate("difference", [new, old])
    assert res.value == "5" and res.output_unit == "percentage_points"


def test_zero_denominator_is_insufficient_evidence():
    with pytest.raises(InsufficientEvidence) as ei:
        calculate("ratio", [make("a"), make("z", value="0")])
    refused(ei.value, "insufficient_evidence")
    assert "denominator is zero" in ei.value.message and ei.value.details["fact_ids"] == ["z"]
    with pytest.raises(InsufficientEvidence) as ei:
        calculate("pct_change", [make("z0", value="0", **dict(zip(("period_start", "period_end"), FY24))), make("n")])
    refused(ei.value, "insufficient_evidence")


def test_missing_value_is_insufficient_evidence_with_reason():
    gone = make("gone", value=None, missing_reason="line item absent from restated table")
    with pytest.raises(InsufficientEvidence) as ei:
        calculate("ratio", [make("a"), gone])
    refused(ei.value, "insufficient_evidence")
    assert ei.value.details["missing_reasons"] == {"gone": "line item absent from restated table"}
    with pytest.raises(InsufficientEvidence) as ei:
        normalize(gone)
    assert ei.value.details["fact_ids"] == ["gone"]


# ---- validation -------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides, message",
    [
        (dict(scale="trillion"), "scale"),
        (dict(kind="weight"), "kind"),
        (dict(currency="inr"), "ISO-4217"),
        (dict(currency="RUPEE"), "ISO-4217"),
        (dict(currency=None), "currency is required"),
        (dict(kind="count", scale="ones"), "currency is only allowed"),
        (dict(kind="percent", currency=None, scale="crore"), "scale 'ones'"),
        (dict(value=1.5, raw_value="1.5"), "float is rejected"),
        (dict(value=True), "float is rejected"),
        (dict(value="NaN"), "finite"),
        (dict(value="Infinity"), "finite"),
        (dict(value=Decimal("NaN")), "finite"),
        (dict(value="20,000"), "not a decimal number"),
        (dict(value="1_000"), "plain decimal"),
        (dict(value="abc"), "not a decimal number"),
        (dict(value="100", raw_value="200"), "does not match"),
        (dict(missing_reason="reported as nil"), "forbidden when value is present"),
        (dict(period_start=date(2025, 4, 1), period_end=date(2025, 3, 31)), "period_start"),
        (dict(available_at=datetime(2025, 5, 20)), "timezone-aware"),
        (dict(source_locator=""), "source_locator"),
        (dict(basis="group"), "basis"),
        (dict(surprise="x"), "Extra inputs"),
    ],
)
def test_fact_validation_rejects_bad_input(overrides, message):
    with pytest.raises(ValidationError) as ei:
        make("bad", **overrides)
    assert message in str(ei.value)


def test_missing_value_requires_reason_and_int_str_decimal_accepted():
    with pytest.raises(ValidationError, match="missing_reason is required"):
        make("x", value=None, missing_reason=None)
    with pytest.raises(ValidationError, match="missing_reason is required"):
        make("x", value=None, missing_reason="   ")
    assert make("i", value=5, raw_value="5").value == Decimal("5")
    assert make("d", value=Decimal("2.50"), raw_value="2.50").value == Decimal("2.50")
    with pytest.raises(ValidationError):
        make("f").__setattr__("value", Decimal(1))  # frozen


def test_policy_validation():
    ts = datetime(2025, 3, 31, tzinfo=UTC)
    with pytest.raises(ValidationError, match="fx_rate_source"):
        ConversionPolicy(fx_rates={"USD->INR": "83"}, fx_rate_as_of=ts)
    with pytest.raises(ValidationError, match="fx_rate_as_of"):
        ConversionPolicy(fx_rates={"USD->INR": "83"}, fx_rate_source="s")
    with pytest.raises(ValidationError, match="float is rejected"):
        ConversionPolicy(fx_rates={"USD->INR": 83.5}, fx_rate_source="s", fx_rate_as_of=ts)
    with pytest.raises(ValidationError, match="USD->INR"):
        ConversionPolicy(fx_rates={"usdinr": "83"}, fx_rate_source="s", fx_rate_as_of=ts)
    with pytest.raises(ValidationError, match="positive"):
        ConversionPolicy(fx_rates={"USD->INR": "0"}, fx_rate_source="s", fx_rate_as_of=ts)
    with pytest.raises(ValidationError, match="timezone-aware"):
        ConversionPolicy(fx_rates={"USD->INR": "83"}, fx_rate_source="s", fx_rate_as_of=datetime(2025, 3, 31))
    assert ConversionPolicy().fx_rates == {}  # no default or guessed rates


def test_source_snapshot_validation():
    ts = datetime(2025, 5, 21, tzinfo=UTC)
    snap = SourceSnapshot(id="s1", provider="synthetic", retrieved_at=ts, content_hash="a" * 64)
    assert snap.published_at is None  # retrieval time is not availability time
    with pytest.raises(ValidationError, match="provider or a url"):
        SourceSnapshot(id="s1", retrieved_at=ts)
    with pytest.raises(ValidationError, match="timezone-aware"):
        SourceSnapshot(id="s1", url="https://example.test/x", retrieved_at=datetime(2025, 5, 21))
    with pytest.raises(ValidationError, match="sha256"):
        SourceSnapshot(id="s1", url="https://example.test/x", retrieved_at=ts, content_hash="XYZ")


# ---- determinism, operations, outputs --------------------------------------


def test_determinism_same_inputs_same_id_and_reordering_changes_it():
    a, b = make("a", value="100"), make("b", value="200")
    r1, r2 = calculate("ratio", [a, b]), calculate("ratio", [make("a", value="100"), make("b", value="200")])
    assert r1.id == r2.id and r1.value == r2.value == "0.5"
    swapped = calculate("ratio", [b, a])
    assert swapped.id != r1.id and swapped.value == "2"
    as_of = datetime(2025, 6, 1, tzinfo=UTC)
    assert calculate("ratio", [a, b], as_of=as_of).id != r1.id
    assert calculate("ratio", [a, b], as_of=as_of.astimezone(timezone(timedelta(hours=5)))).id == calculate(
        "ratio", [a, b], as_of=as_of
    ).id
    assert calculate("ratio", [a, make("b", value="200", raw_unit="INR crore")]).id != r1.id


def test_pct_change_sign_and_abs_old_handling():
    def pair(old, new):
        return [
            make("o", value=old, **dict(zip(("period_start", "period_end"), FY24))),
            make("n", value=new),
        ]

    assert calculate("pct_change", pair("100", "150")).value == "50"
    assert calculate("pct_change", pair("100", "50")).value == "-50"
    assert calculate("pct_change", pair("-100", "-50")).value == "50"  # improvement from a loss is positive
    assert calculate("pct_change", pair("-100", "-150")).value == "-50"
    assert calculate("pct_change", pair("100", "0")).value == "-100"
    third = calculate("pct_change", pair("3", "4"))
    assert third.output_unit == "percent" and third.value.startswith("33.33333333")


def test_compare_periods_returns_pct_change_and_difference():
    old = make("old", value="100", **dict(zip(("period_start", "period_end"), FY24)))
    new = make("new", value="150")
    both = compare_periods(old, new)
    assert both["pct_change"].value == "50"
    assert both["difference"].value == "500000000" and both["difference"].output_unit == "INR ones"
    assert both["difference"].inputs[0]["fact_id"] == "new"


def test_difference_period_rules():
    assets = make("ca", metric="current_assets", value="50")
    liabs = make("cl", metric="current_liabilities", value="20")
    assert calculate("difference", [assets, liabs]).value == "300000000"  # different metrics, same period
    same_a, same_b = make("a", value="50"), make("b", value="20")
    with pytest.raises(PeriodMismatch):
        calculate("difference", [same_a, same_b])  # same metric, same period: not a comparison
    assert calculate("difference", [same_a, same_b], same_period=True).value == "300000000"
    with pytest.raises(PeriodMismatch):  # different metrics must still share the identical period
        calculate("difference", [assets, make("cl2", metric="current_liabilities", **dict(zip(("period_start", "period_end"), FY24)))])


def test_unknown_operation_and_wrong_arity_raise_value_error():
    with pytest.raises(ValueError) as ei:
        calculate("sum", [make("a"), make("b")])
    for op in APPROVED_OPERATIONS:
        assert op in str(ei.value)
    with pytest.raises(ValueError):
        calculate("ratio", [make("a")])
    with pytest.raises(ValueError):
        calculate("ratio", [make("a"), make("b"), make("c")])


def test_unverified_facts_warn_and_verified_do_not():
    res = calculate("ratio", [make("a"), make("b", extraction_status="verified")])
    assert res.warnings == ["input fact a extraction_status is unverified"] or any(
        "a extraction_status is unverified" in w for w in res.warnings
    )
    assert not any("input fact b" in w for w in res.warnings)


def _no_floats(obj) -> bool:
    if isinstance(obj, float):
        return False
    if isinstance(obj, dict):
        return all(_no_floats(v) for v in obj.values())
    if isinstance(obj, list):
        return all(_no_floats(v) for v in obj)
    return True


def test_outputs_have_no_floats_and_json_round_trip():
    policy = ConversionPolicy(
        fx_rates={"USD->INR": "83.5"}, fx_rate_source="synthetic", fx_rate_as_of=datetime(2025, 3, 31, tzinfo=UTC)
    )
    usd = make("usd", currency="USD", scale="million", raw_unit="$ million")
    res = calculate("ratio", [usd, make("inr")], policy=policy, as_of=datetime(2025, 6, 1, tzinfo=UTC))
    assert isinstance(res.value, str) and all(isinstance(r["normalized_value"], str) for r in res.inputs)
    dumped = res.model_dump(mode="json")
    assert _no_floats(dumped) and json.loads(json.dumps(dumped)) == dumped
    assert Calculation.model_validate_json(res.model_dump_json()) == res
    fact = make("rt")
    assert FinancialFact.model_validate_json(fact.model_dump_json()) == fact
    assert json.loads(fact.model_dump_json())["value"] == "100"
    snap = SourceSnapshot(id="s", provider="p", retrieved_at=datetime(2025, 5, 21, tzinfo=UTC))
    assert SourceSnapshot.model_validate_json(snap.model_dump_json()) == snap


def test_error_codes_and_subclasses():
    assert ERROR_CODES == (
        "basis_mismatch",
        "period_mismatch",
        "fx_required",
        "not_available_as_of",
        "provider_rate_limited",
        "insufficient_evidence",
        "unit_mismatch",
        "entity_mismatch",
        "provider_auth_failed",
        "provider_unavailable",
    )
    classes = [BasisMismatch, PeriodMismatch, FxRequired, NotAvailableAsOf, ProviderRateLimited, InsufficientEvidence,
               UnitMismatch, EntityMismatch, ProviderAuthFailed, ProviderUnavailable]
    assert [c.code for c in classes] == list(ERROR_CODES)
    exc = ProviderRateLimited("slow down", {"retry_after": Decimal("1.5"), "at": datetime(2025, 1, 1, tzinfo=UTC)})
    assert isinstance(exc, FactContractError)
    refused(exc, "provider_rate_limited")
    assert exc.to_dict()["details"]["retry_after"] == "1.5"


# ---- review fixes -----------------------------------------------------------


def test_calculation_id_is_value_sensitive_even_when_raw_text_is_not_numeric():
    raw = "as reported in the annual report"
    a1, a2 = make("a", value="100", raw_value=raw), make("a", value="999", raw_value=raw)
    b = make("b", value="50")
    r1, r2 = calculate("ratio", [a1, b]), calculate("ratio", [a2, b])
    assert r1.value != r2.value and r1.id != r2.id
    # other identity fields also feed the hash
    assert calculate("ratio", [make("a", metric="net_profit", raw_value=raw), b]).id != calculate(
        "ratio", [make("a", raw_value=raw), b]
    ).id
    assert calculate("ratio", [make("a", entity_id="INFY.NS", raw_value=raw), make("b", entity_id="INFY.NS")]).id != r1.id


@pytest.mark.parametrize(
    "raw, value, ok",
    [
        ("Rs 100 crore", "100", True),
        ("Rs 100 crore", "1", False),
        ("₹ 1,00,000", "100000", True),
        ("(100)", "100", False),  # parentheses mean negative
        ("(100)", "-100", True),
        ("-100", "100", False),
        ("-100", "-100", True),
        ("12.5%", "12.5", True),
        ("Q4 FY25 100", "7", True),  # several numbers: provenance only
        ("n/a", "7", True),  # no number: provenance only
    ],
)
def test_raw_value_cross_check(raw, value, ok):
    if ok:
        assert make("r", value=value, raw_value=raw).value == Decimal(value)
    else:
        with pytest.raises(ValidationError, match="does not match"):
            make("r", value=value, raw_value=raw)


@pytest.mark.parametrize(
    "bad",
    ["1" * 31, "1e999999999999", "1e31", "1e-31", 10**5000, 10**40 + 1, Decimal("1E+31"), "٣٤٥", "１２３", "1" * 500, "0E+99999"],
    ids=["31digits", "huge_exp", "exp31", "exp-31", "huge_int", "41digit_int", "decimal_exp31", "arabic", "fullwidth", "500digits", "zero_huge_exp"],
)
def test_huge_or_non_ascii_values_are_clean_validation_errors(bad):
    with pytest.raises(ValidationError):
        make("big", value=bad, raw_value="provenance")
    with pytest.raises(ValidationError):
        ConversionPolicy(fx_rates={"USD->INR": bad}, fx_rate_source="s", fx_rate_as_of=datetime(2025, 3, 31, tzinfo=UTC))


def test_bounds_edges_accepted():
    assert make("e", value="1" * 30, raw_value="x").value == Decimal("1" * 30)
    assert make("e", value="1e30", raw_value="x").value == Decimal("1E+30")
    assert make("e", value="1e-30", raw_value="x").value == Decimal("1E-30")
    assert make("e", value="1000000000000000000000000000000", raw_value="x")  # 1e29


def test_availability_is_checked_before_missing_and_zero_details_leak():
    as_of = datetime(2025, 4, 30, tzinfo=UTC)
    ok = make("ok", available_at=datetime(2025, 4, 1, tzinfo=UTC))
    late_zero = make("late_zero", value="0", available_at=datetime(2025, 5, 20, tzinfo=UTC))
    with pytest.raises(NotAvailableAsOf) as ei:
        calculate("ratio", [ok, late_zero], as_of=as_of)
    assert "zero" not in ei.value.message and "denominator" not in json.dumps(ei.value.to_dict())
    late_missing = make("late_missing", value=None, available_at=datetime(2025, 5, 20, tzinfo=UTC))
    with pytest.raises(NotAvailableAsOf) as ei:
        calculate("ratio", [ok, late_missing], as_of=as_of)
    assert "missing_reasons" not in ei.value.details
    # once available, the zero is reported
    with pytest.raises(InsufficientEvidence):
        calculate("ratio", [ok, make("z", value="0", available_at=datetime(2025, 4, 2, tzinfo=UTC))], as_of=as_of)


def test_available_at_equal_to_as_of_is_allowed_and_one_microsecond_later_refused():
    as_of = datetime(2025, 4, 30, 12, 0, tzinfo=UTC)
    a, b = make("a", available_at=as_of), make("b", available_at=as_of - timedelta(days=1))
    assert "available_as_of" in calculate("ratio", [a, b], as_of=as_of).checks_passed
    late = make("late", available_at=as_of + timedelta(microseconds=1))
    with pytest.raises(NotAvailableAsOf):
        calculate("ratio", [late, b], as_of=as_of)


def test_thirty_digit_operands_differing_in_last_digit_are_distinguishable():
    old = make("old", value="123456789012345678901234567890", scale="ones", raw_value="x",
               **dict(zip(("period_start", "period_end"), FY24)))
    new = make("new", value="123456789012345678901234567891", scale="ones", raw_value="x")
    change = Decimal(calculate("pct_change", [old, new]).value)
    assert change > 0 and change < Decimal("1E-26")
    assert calculate("ratio", [new, old.model_copy(update=dict(id="old2", period_start=FY25[0], period_end=FY25[1]))]).value != "1"


def test_negative_zero_is_formatted_as_zero():
    zero, five = make("z", value="0"), make("f", value="-5")
    assert calculate("ratio", [zero, five]).value == "0"  # Decimal 0 / -5 is -0
    assert calculate("ratio", [make("nz", value="-0", raw_value="-0"), make("f", value="5")]).value == "0"
    assert calculate("difference", [make("a", value="5"), make("b", value="5", metric="other")]).value == "0"


@pytest.mark.parametrize("field", ["metric", "source_locator", "entity_id", "source_id", "raw_unit", "id"])
def test_whitespace_only_text_rejected_and_text_stripped(field):
    with pytest.raises(ValidationError, match="whitespace-only"):
        make("w", **{field: "   "})
    assert make("w", metric="  revenue  ").metric == "revenue"


def test_calculation_and_policy_are_deeply_immutable():
    rates = {"USD->INR": "83.5"}
    policy = ConversionPolicy(fx_rates=rates, fx_rate_source="s", fx_rate_as_of=datetime(2025, 3, 31, tzinfo=UTC))
    rates["USD->INR"] = "1"
    rates["EUR->INR"] = "90"
    assert dict(policy.fx_rates) == {"USD->INR": Decimal("83.5")}
    with pytest.raises(TypeError):
        policy.fx_rates["USD->INR"] = Decimal(1)
    with pytest.raises(TypeError):
        policy.fx_rates.update({"EUR->INR": Decimal(1)})
    assert copy.deepcopy(policy) == policy
    res = calculate("ratio", [make("a"), make("b")])
    assert isinstance(res.inputs, tuple) and isinstance(res.warnings, tuple) and isinstance(res.checks_passed, tuple)
    with pytest.raises(TypeError):
        res.inputs[0]["raw_value"] = "tampered"
    with pytest.raises(AttributeError):
        res.warnings.append("x")  # type: ignore[attr-defined]
    assert json.loads(res.model_dump_json())["inputs"][0]["raw_value"] == "100"
    assert Calculation.model_validate_json(res.model_dump_json()) == res
    assert policy.model_dump(mode="json")["fx_rates"] == {"USD->INR": "83.5"}
    with pytest.raises(ValidationError, match="positive"):
        ConversionPolicy(fx_rates={"USD->INR": "-1"}, fx_rate_source="s", fx_rate_as_of=datetime(2025, 3, 31, tzinfo=UTC))


def test_duplicate_fact_id_in_one_call_is_refused():
    with pytest.raises(ValueError, match="supplied twice"):
        calculate("ratio", [make("a", value="1"), make("a", value="2")])
    with pytest.raises(ValueError, match="supplied twice"):
        calculate("ratio", [make("a"), make("a")])


def test_period_warnings_for_unspecified_convention_and_non_adjacent_periods():
    def pair(conv, old_period):
        return [
            make("o", fiscal_convention=conv, period_start=old_period[0], period_end=old_period[1]),
            make("n", fiscal_convention=conv),
        ]

    adjacent = calculate("pct_change", pair("FY Apr-Mar", FY24))
    assert not any("not adjacent" in w or "fiscal convention" in w for w in adjacent.warnings)
    none_conv = calculate("pct_change", pair(None, FY24))
    assert "fiscal convention unspecified for both periods" in none_conv.warnings
    yoy_q = [
        make("o", period_start=date(2023, 4, 1), period_end=date(2023, 6, 30)),
        make("n", period_start=date(2024, 4, 1), period_end=date(2024, 6, 30)),
    ]
    assert any("not adjacent" in w for w in calculate("pct_change", yoy_q).warnings)
    both = compare_periods(*pair(None, FY24))
    assert "fiscal convention unspecified for both periods" in both["pct_change"].warnings
    # ratio (identical period) never emits these
    assert not any("fiscal convention" in w for w in calculate("ratio", [make("a"), make("b")]).warnings)


@pytest.mark.parametrize("cls", ["ProviderRateLimited", "ProviderAuthFailed", "ProviderUnavailable"])
def test_provider_errors_carry_details_and_serialize(cls):
    import quant_brain.core.financial_facts as ff

    exc = getattr(ff, cls)(
        "provider said no",
        {"provider": "synthetic", "retry_after": Decimal("2.5"), "at": datetime(2025, 1, 1, tzinfo=UTC), "ids": ("a", "b")},
    )
    payload = json.loads(json.dumps(exc.to_dict()))
    assert payload["code"] == exc.code and payload["details"]["retry_after"] == "2.5"
    assert payload["details"]["ids"] == ["a", "b"] and payload["details"]["at"].startswith("2025-01-01")


def test_decimal_exceptions_surface_as_insufficient_evidence(monkeypatch):
    import quant_brain.core.fact_engine as fe
    from decimal import Overflow

    def boom(*args, **kwargs):
        raise Overflow("synthetic")

    monkeypatch.setattr(fe, "_check_kinds", boom)
    with pytest.raises(InsufficientEvidence) as ei:
        calculate("ratio", [make("a"), make("b")])
    refused(ei.value, "insufficient_evidence")
    assert ei.value.details["decimal_error"] == "Overflow"
