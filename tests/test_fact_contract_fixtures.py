"""Data-driven contract fixtures for the financial-fact engine.

Every case in tests/fixtures/fact_contract/cases.json is synthetic. The suite checks that the
engine honours the documented contract (computed value, exact refusal code, echoed inputs). It
is not an accuracy benchmark. See tests/fixtures/fact_contract/README.md.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from quant_brain.core.fact_engine import calculate, compare_periods, fact_coverage
from quant_brain.core.financial_facts import ERROR_CODES, ConversionPolicy, FactContractError, FinancialFact

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "fact_contract" / "cases.json"
OPERATIONS = {"ratio", "difference", "pct_change", "compare_periods", "coverage"}
REQUIRED_FACT_KEYS = {
    "id", "entity_id", "metric", "scale", "kind", "raw_value", "raw_unit",
    "period_start", "period_end", "basis", "source_id", "source_locator",
}
# Codes the engine can raise from a calculation; provider_* come from the retrieval layer.
CALCULATION_ERROR_CODES = tuple(code for code in ERROR_CODES if not code.startswith("provider_"))

FIXTURE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
CASES: list[dict[str, Any]] = FIXTURE["cases"]
CASE_IDS = [case["id"] for case in CASES]


def _dt(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def _policy(spec: dict[str, Any] | None) -> ConversionPolicy | None:
    if spec is None:
        return None
    return ConversionPolicy(
        fx_rates=spec.get("fx_rates", {}),
        fx_rate_source=spec.get("source"),
        fx_rate_as_of=_dt(spec.get("as_of")),
    )


def _run(case: dict[str, Any]) -> Any:
    facts = [FinancialFact(**row) for row in case["facts"]]
    operation = case["operation"]
    if operation == "coverage":
        return fact_coverage(facts)
    as_of = _dt(case["as_of"])
    policy = _policy(case["policy"])
    if operation == "compare_periods":
        return compare_periods(facts[0], facts[1], as_of=as_of, policy=policy)
    return calculate(operation, facts, as_of=as_of, policy=policy)


def _assert_echo(calc: Any, echo: list[dict[str, Any]]) -> None:
    rows = {row["fact_id"]: row for row in calc.inputs}
    for wanted in echo:
        row = rows[wanted["fact_id"]]
        for key, value in wanted.items():
            if key != "fact_id":
                assert row.get(key) == value, f"{wanted['fact_id']}.{key}: {row.get(key)!r} != {value!r}"


def test_fixture_declares_itself_synthetic():
    assert FIXTURE.get("synthetic") is True
    note = FIXTURE.get("note")
    assert isinstance(note, str) and "synthetic" in note.lower()


def test_fixture_has_at_least_30_cases_with_unique_ids():
    assert len(CASES) >= 30
    assert len(CASE_IDS) == len(set(CASE_IDS))


@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_case_is_well_formed(case):
    assert case["operation"] in OPERATIONS
    expect = case["expect"]
    assert expect["result"] in {"computed", "refused"}
    if expect["result"] == "refused":
        assert expect["error_code"] in ERROR_CODES
    else:
        assert "value" in expect
        if case["operation"] == "coverage":
            assert set(expect["counts"]) == {"total", "with_value", "missing"}
    as_of = _dt(case["as_of"])
    assert as_of is None or as_of.utcoffset() is not None
    for row in case["facts"]:
        assert REQUIRED_FACT_KEYS <= set(row), case["id"]


@pytest.mark.parametrize("case", CASES, ids=CASE_IDS)
def test_fixture_case(case):
    expect = case["expect"]

    if expect["result"] == "refused":
        with pytest.raises(FactContractError) as info:
            _run(case)
        assert info.value.code == expect["error_code"]
        assert json.dumps(info.value.to_dict())
        return

    output = _run(case)

    if case["operation"] == "coverage":
        assert output["coverage"] == expect["value"]
        for key, wanted in expect["counts"].items():
            assert output[key] == wanted, key
        return

    if case["operation"] == "compare_periods":
        calc = output["pct_change"]
        assert output["difference"].value == expect["difference_value"]
    else:
        calc = output
    assert calc.value == expect["value"]
    _assert_echo(calc, expect.get("inputs_echo", []))
    for fragment in expect.get("warnings_contain", []):
        assert any(fragment in warning for warning in calc.warnings), fragment


def test_every_calculation_error_code_is_covered():
    covered = {case["expect"]["error_code"] for case in CASES if case["expect"]["result"] == "refused"}
    missing = sorted(set(CALCULATION_ERROR_CODES) - covered)
    assert not missing, f"no fixture case refuses with: {missing}"
