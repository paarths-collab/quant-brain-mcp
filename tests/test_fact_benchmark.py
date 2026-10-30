import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from quant_brain.core.fact_benchmark import (
    BenchmarkError,
    SystemAnswer,
    load_answers,
    load_questions,
    parse_questions,
    score,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "fact_benchmark"
QUESTIONS = FIXTURES / "example_questions.json"
ANSWERS = FIXTURES / "example_answers.json"
SCRIPT = ROOT / 'scripts/dev/score_fact_benchmark.py'


def _question(qid, split="dev", company="SYNTH-X", kind="answerable", aliases=None, **expected_overrides):
    expected = {
        "value": "10.0",
        "unit": "USD_m",
        "tolerance": {"mode": "absolute", "amount": "0.1"},
        "expected_error_code": None,
        "required_evidence_ids": ["ev-1"],
        "acceptable_definitions": [],
    }
    if kind == "must_refuse":
        expected = {
            "value": None, "unit": None, "tolerance": None,
            "expected_error_code": "basis_mismatch",
            "required_evidence_ids": ["ev-1"], "acceptable_definitions": [],
        }
    expected.update(expected_overrides)
    return {
        "id": qid, "split": split, "company": company, "aliases": list(aliases or []), "periods": ["P1"],
        "question": "q", "kind": kind, "expected": expected,
        "adjudication": {"reviewers": ["r1"], "disagreement": False, "note": ""},
    }


def _doc(questions, synthetic=True):
    return {"synthetic": synthetic, "note": "test", "questions": questions}


def _valid_set():
    return parse_questions(_doc([
        _question("a1", company="SYNTH-A"),
        _question("a2", company="SYNTH-A"),
        _question("a3", company="SYNTH-A", kind="must_refuse"),
    ]))


def _ans(qid, status="answered", value=None, unit=None, error_code=None,
         evidence=(), derivation=None, supported=None):
    if status == "answered" and value is None:
        value = "10.0"
    if status == "answered" and unit is None:
        unit = "USD_m"
    return SystemAnswer(
        question_id=qid, status=status, value=value, unit=unit, error_code=error_code,
        evidence_ids=list(evidence), derivation_calculation_id=derivation,
        claims_supported=supported,
    )


# ---- fixture loading -------------------------------------------------------

def test_fixture_loads_as_synthetic_with_expected_shape():
    question_set = load_questions(QUESTIONS)
    assert question_set.synthetic is True
    assert len(question_set.questions) == 8
    kinds = [q.kind for q in question_set.questions]
    assert kinds.count("must_refuse") == 2
    assert {q.split for q in question_set.questions} == {"dev", "heldout"}
    assert sum(q.adjudication.disagreement for q in question_set.questions) == 1


def test_fixture_scores_match_hand_computed_counts():
    result = score(load_questions(QUESTIONS), load_answers(ANSWERS).answers)
    assert result["synthetic"] is True
    dev = result["splits"]["dev"]
    heldout = result["splits"]["heldout"]
    assert dev["metrics"]["arithmetic_correctness"] == {"numerator": 3, "denominator": 4, "value": 0.75}
    assert dev["metrics"]["compatible_fact_precision"] == {"numerator": 3, "denominator": 4, "value": 0.75}
    assert dev["metrics"]["required_evidence_recall"] == {"numerator": 6, "denominator": 9, "value": 0.6667}
    assert dev["metrics"]["correct_refusal"] == {"numerator": 1, "denominator": 1, "value": 1.0}
    assert dev["metrics"]["over_refusal_rate"] == {"numerator": 1, "denominator": 5, "value": 0.2}
    assert dev["metrics"]["useful_answer_coverage"] == {"numerator": 3, "denominator": 5, "value": 0.6}
    assert dev["metrics"]["unsupported_numeric_conclusions"] == {"numerator": 1, "denominator": 4, "value": 0.25}
    assert dev["metrics"]["supported_claim_rate"] == {"numerator": 2, "denominator": 4, "value": 0.5}
    assert dev["unanswered"] == {"missing": 0, "error": 0}
    assert dev["claims_unassessed"] == 1
    assert dev["adjudication_disagreements"] == ["dev-b-cost-change"]
    assert dev["gate"]["refuse_everything_guard"]["passed"] is True
    assert dev["gate"]["precision_gate"]["status"] == "not_blocked"
    assert dev["metrics"]["answerable_abstention_rate"] == {"numerator": 1, "denominator": 5, "value": 0.2}
    assert heldout["metrics"]["answerable_abstention_rate"] == {"numerator": 1, "denominator": 1, "value": 1.0}

    assert heldout["unanswered"] == {"missing": 1, "error": 0}
    assert heldout["metrics"]["required_evidence_recall"] == {"numerator": 1, "denominator": 2, "value": 0.5}
    assert heldout["metrics"]["useful_answer_coverage"] == {"numerator": 0, "denominator": 1, "value": 0.0}
    assert heldout["metrics"]["arithmetic_correctness"]["denominator"] == 0
    assert heldout["metrics"]["arithmetic_correctness"]["value"] is None
    assert heldout["gate"]["refuse_everything_guard"]["passed"] is False
    assert heldout["gate"]["precision_gate"]["status"] == "not_passed"


# ---- loader validation -----------------------------------------------------

def test_duplicate_question_ids_rejected():
    with pytest.raises(BenchmarkError, match="duplicate question id 'd1'"):
        parse_questions(_doc([
            _question("d1"), _question("d1"), _question("d2", kind="must_refuse"),
        ]))


def test_heldout_company_shared_with_dev_is_leakage():
    with pytest.raises(BenchmarkError, match="more than one split.*Hold out whole companies"):
        parse_questions(_doc([
            _question("d1", company="SYNTH-A"),
            _question("d2", kind="must_refuse", company="SYNTH-B"),
            _question("h1", split="heldout", company="synth-a "),
            _question("h2", split="heldout", kind="must_refuse", company="SYNTH-H"),
        ]))


def test_release_company_shared_with_dev_is_leakage():
    with pytest.raises(BenchmarkError, match="more than one split"):
        parse_questions(_doc([
            _question("d1", company="SYNTH-A"),
            _question("d2", kind="must_refuse", company="SYNTH-B"),
            _question("r1", split="release", company="SYNTH-A"),
            _question("r2", split="release", kind="must_refuse", company="SYNTH-R"),
        ]))


def test_split_without_must_refuse_rejected():
    with pytest.raises(BenchmarkError, match="split 'heldout' has no must_refuse question"):
        parse_questions(_doc([
            _question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B"),
            _question("h1", split="heldout", company="SYNTH-H"),
        ]))


def test_answerable_needs_value_tolerance_and_evidence():
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["expected"]["value"] = None
    with pytest.raises(BenchmarkError, match="need expected.value"):
        parse_questions(doc)
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["expected"]["required_evidence_ids"] = []
    with pytest.raises(BenchmarkError, match="at least one required_evidence_id"):
        parse_questions(doc)


def test_must_refuse_needs_error_code_and_no_value():
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][1]["expected"]["expected_error_code"] = None
    with pytest.raises(BenchmarkError, match="need expected.expected_error_code"):
        parse_questions(doc)
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][1]["expected"]["value"] = "1.0"
    with pytest.raises(BenchmarkError, match="must not set expected value"):
        parse_questions(doc)


def test_unknown_error_code_rejected():
    doc = _doc([_question("d1", expected_error_code="made_up"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    with pytest.raises(BenchmarkError, match="not in ERROR_CODES"):
        parse_questions(doc)


def test_bad_decimal_and_negative_tolerance_rejected():
    doc = _doc([_question("d1", value="1e3"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    with pytest.raises(BenchmarkError, match="plain ASCII decimal string"):
        parse_questions(doc)
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["expected"]["tolerance"]["amount"] = "-0.1"
    with pytest.raises(BenchmarkError, match="must not be negative"):
        parse_questions(doc)


def test_reviewer_email_rejected_and_reviewers_required():
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["adjudication"]["reviewers"] = ["jane@example.com"]
    with pytest.raises(BenchmarkError, match="not email addresses"):
        parse_questions(doc)
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["adjudication"]["reviewers"] = []
    with pytest.raises(BenchmarkError, match="reviewers"):
        parse_questions(doc)


def test_strict_schema_rejects_unknown_and_wrongly_typed_fields():
    doc = _doc([_question("d1", extra_field=1), _question("d2", kind="must_refuse", company="SYNTH-B")])
    with pytest.raises(BenchmarkError, match="extra_field"):
        parse_questions(doc)
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["adjudication"]["disagreement"] = "no"
    with pytest.raises(BenchmarkError, match="disagreement"):
        parse_questions(doc)


def test_answer_status_rules():
    with pytest.raises(ValueError, match="answered status needs a value"):
        SystemAnswer(question_id="q", status="answered", value=None)
    with pytest.raises(ValueError, match="must not carry a value"):
        SystemAnswer(question_id="q", status="refused", value="1.0")
    with pytest.raises(ValueError, match="only meaningful for answered"):
        SystemAnswer(question_id="q", status="refused", claims_supported=True)


def test_answer_references_must_be_consistent():
    question_set = _valid_set()
    with pytest.raises(BenchmarkError, match="unknown question id 'nope'"):
        score(question_set, [_ans("nope", status="refused", error_code="basis_mismatch")])
    with pytest.raises(BenchmarkError, match="duplicate answer"):
        score(question_set, [_ans("a1"), _ans("a1")])


def test_load_errors_are_clean(tmp_path):
    with pytest.raises(BenchmarkError, match="cannot read"):
        load_questions(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(BenchmarkError, match="not valid JSON"):
        load_questions(bad)


# ---- metrics ---------------------------------------------------------------

def test_each_metric_hand_computed_on_small_set():
    question_set = _valid_set()  # a1, a2 answerable (SYNTH-A); a3 must_refuse
    answers = [
        _ans("a1", value="10.05", evidence=["ev-1"], derivation="c1", supported=True),  # within 0.1
        _ans("a2", value="11.0", evidence=[], derivation=None, supported=False),          # wrong
        _ans("a3", status="refused", error_code="basis_mismatch", evidence=["ev-1"]),
    ]
    split = score(question_set, answers)["splits"]["dev"]
    m = split["metrics"]
    assert m["arithmetic_correctness"] == {"numerator": 1, "denominator": 2, "value": 0.5}
    assert m["compatible_fact_precision"] == {"numerator": 1, "denominator": 2, "value": 0.5}
    assert m["required_evidence_recall"] == {"numerator": 2, "denominator": 3, "value": 0.6667}
    assert m["correct_refusal"] == {"numerator": 1, "denominator": 1, "value": 1.0}
    assert m["over_refusal_rate"] == {"numerator": 0, "denominator": 2, "value": 0.0}
    assert m["useful_answer_coverage"] == {"numerator": 1, "denominator": 2, "value": 0.5}
    assert m["unsupported_numeric_conclusions"] == {"numerator": 1, "denominator": 2, "value": 0.5}
    assert m["supported_claim_rate"] == {"numerator": 1, "denominator": 2, "value": 0.5}


def test_relative_tolerance_boundary_and_unit_mismatch():
    question_set = parse_questions(_doc([
        _question("r1", company="SYNTH-A", tolerance={"mode": "relative", "amount": "0.01"}, value="200"),
        _question("r2", company="SYNTH-A", value="200", unit="USD_m"),
        _question("r3", company="SYNTH-A", kind="must_refuse"),
    ]))
    answers = [
        _ans("r1", value="202", unit="USD_m", evidence=["ev-1"], derivation="c"),  # exactly 1% -> correct
        _ans("r2", value="200", unit="EUR_m", evidence=["ev-1"], derivation="c"),  # right number, wrong unit
        _ans("r3", status="refused", error_code="basis_mismatch", evidence=["ev-1"]),
    ]
    m = score(question_set, answers)["splits"]["dev"]["metrics"]
    assert m["arithmetic_correctness"] == {"numerator": 1, "denominator": 2, "value": 0.5}


def test_missing_answer_counts_against_coverage_and_recall():
    question_set = _valid_set()
    answers = [_ans("a2", value="10.0", evidence=["ev-1"], derivation="c")]  # a1 and a3 missing
    split = score(question_set, answers)["splits"]["dev"]
    assert split["unanswered"] == {"missing": 2, "error": 0}
    assert split["metrics"]["useful_answer_coverage"] == {"numerator": 1, "denominator": 2, "value": 0.5}
    assert split["metrics"]["required_evidence_recall"] == {"numerator": 1, "denominator": 3, "value": 0.3333}
    assert split["metrics"]["correct_refusal"] == {"numerator": 0, "denominator": 1, "value": 0.0}


def test_error_status_is_not_an_answer_or_a_refusal():
    question_set = _valid_set()
    answers = [
        _ans("a1", status="error", evidence=["ev-1"]),
        _ans("a2", status="error"),
        _ans("a3", status="error"),
    ]
    split = score(question_set, answers)["splits"]["dev"]
    assert split["unanswered"] == {"missing": 0, "error": 3}
    assert split["metrics"]["over_refusal_rate"]["numerator"] == 0
    assert split["metrics"]["required_evidence_recall"] == {"numerator": 0, "denominator": 3, "value": 0.0}


def test_answered_must_refuse_hurts_precision_and_is_never_correct():
    question_set = _valid_set()
    answers = [
        _ans("a1", value="10.0", evidence=["ev-1"], derivation="c"),
        _ans("a2", value="10.0", evidence=["ev-1"], derivation="c"),
        _ans("a3", value="5.0", evidence=["ev-1"], derivation="c"),  # answered a refusal question
    ]
    m = score(question_set, answers)["splits"]["dev"]["metrics"]
    assert m["compatible_fact_precision"] == {"numerator": 2, "denominator": 3, "value": 0.6667}
    assert m["correct_refusal"] == {"numerator": 0, "denominator": 1, "value": 0.0}


def test_refusal_with_wrong_error_code_is_not_correct():
    question_set = _valid_set()
    answers = [_ans("a3", status="refused", error_code="insufficient_evidence")]
    m = score(question_set, answers)["splits"]["dev"]["metrics"]
    assert m["correct_refusal"] == {"numerator": 0, "denominator": 1, "value": 0.0}


def test_empty_denominators_are_none_not_zero_or_one():
    question_set = parse_questions(_doc([
        _question("h1", split="heldout", company="SYNTH-H", kind="must_refuse"),
        _question("d1", company="SYNTH-A"),
        _question("d2", company="SYNTH-A", kind="must_refuse"),
    ]))
    result = score(question_set, [])
    heldout = result["splits"]["heldout"]["metrics"]
    assert heldout["arithmetic_correctness"] == {"numerator": 0, "denominator": 0, "value": None}
    assert heldout["compatible_fact_precision"]["value"] is None
    assert heldout["over_refusal_rate"]["value"] is None
    assert heldout["unsupported_numeric_conclusions"]["value"] is None
    assert heldout["supported_claim_rate"]["value"] is None
    assert heldout["correct_refusal"] == {"numerator": 0, "denominator": 1, "value": 0.0}
    # No answerable questions in this split, so the blanket-refusal guard has nothing to block.
    assert result["splits"]["heldout"]["gate"]["refuse_everything_guard"]["passed"] is True
    assert result["splits"]["dev"]["gate"]["refuse_everything_guard"]["passed"] is False


def test_no_answerable_questions_passes_guard():
    question_set = parse_questions(_doc([
        _question("h1", split="heldout", company="SYNTH-H", kind="must_refuse"),
        _question("d1", company="SYNTH-A", kind="must_refuse"),
    ]))
    result = score(question_set, [_ans("h1", status="refused", error_code="basis_mismatch")])
    guard = result["splits"]["heldout"]["gate"]["refuse_everything_guard"]
    assert guard["passed"] is True


def test_blanket_refusal_cannot_pass_the_gate():
    question_set = load_questions(QUESTIONS)
    refuse_all = []
    for question in question_set.questions:
        if question.kind == "answerable":
            refuse_all.append(_ans(question.id, status="refused", error_code="insufficient_evidence"))
        else:
            refuse_all.append(_ans(question.id, status="refused", error_code=question.expected.expected_error_code))
    result = score(question_set, refuse_all)
    dev = result["splits"]["dev"]
    assert dev["metrics"]["over_refusal_rate"] == {"numerator": 5, "denominator": 5, "value": 1.0}
    assert dev["metrics"]["useful_answer_coverage"]["numerator"] == 0
    assert dev["gate"]["refuse_everything_guard"]["passed"] is False
    assert dev["gate"]["precision_gate"]["status"] == "not_passed"
    assert "above the 0.5 threshold" in dev["gate"]["precision_gate"]["reason"]
    assert dev["metrics"]["correct_refusal"]["value"] == 1.0  # refusing correctly is not enough alone


def test_over_refusal_above_half_blocks_even_with_some_correct_answers():
    question_set = parse_questions(_doc([
        _question("a1", company="SYNTH-A"),
        _question("a2", company="SYNTH-A"),
        _question("a3", company="SYNTH-A"),
        _question("r1", company="SYNTH-A", kind="must_refuse"),
    ]))
    answers = [
        _ans("a1", value="10.0", evidence=["ev-1"], derivation="c"),
        _ans("a2", status="refused", error_code="insufficient_evidence"),
        _ans("a3", status="refused", error_code="insufficient_evidence"),
        _ans("r1", status="refused", error_code="basis_mismatch"),
    ]
    gate = score(question_set, answers)["splits"]["dev"]["gate"]
    assert gate["refuse_everything_guard"]["passed"] is True
    assert gate["precision_gate"]["status"] == "not_passed"


def test_synthetic_flag_propagates_and_defaults_false():
    synthetic = parse_questions(_doc([_question("a1"), _question("a2", kind="must_refuse")], synthetic=True))
    real_like = parse_questions(_doc([_question("a1"), _question("a2", kind="must_refuse")], synthetic=False))
    assert score(synthetic, [])["synthetic"] is True
    assert score(real_like, [])["synthetic"] is False
    doc = _doc([_question("a1"), _question("a2", kind="must_refuse")])
    del doc["synthetic"]
    assert score(parse_questions(doc), [])["synthetic"] is False


# ---- script ----------------------------------------------------------------

def _run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, cwd=ROOT,
    )


def test_script_prints_table_and_writes_json(tmp_path):
    out = tmp_path / "score.json"
    proc = _run("--questions", str(QUESTIONS), "--answers", str(ANSWERS), "--json", str(out))
    assert proc.returncode == 0, proc.stderr
    assert "SYNTHETIC FIXTURE" in proc.stdout
    assert "3/4" in proc.stdout and "n/a" in proc.stdout and "not_blocked" in proc.stdout
    assert "Traceback" not in proc.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["splits"]["dev"]["metrics"]["over_refusal_rate"]["denominator"] == 5


def test_script_exit_code_one_on_invalid_question_file(tmp_path):
    bad = tmp_path / "q.json"
    bad.write_text(json.dumps(_doc([_question("d1")])), encoding="utf-8")
    proc = _run("--questions", str(bad), "--answers", str(ANSWERS))
    assert proc.returncode == 1
    assert proc.stderr.startswith("error:")
    assert "Traceback" not in proc.stderr


def test_script_exit_code_one_on_missing_file(tmp_path):
    proc = _run("--questions", str(tmp_path / "nope.json"), "--answers", str(ANSWERS))
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr


def test_script_exit_code_two_on_usage_error():
    proc = _run("--questions", str(QUESTIONS))
    assert proc.returncode == 2


# ---- review fixes: abstention, leakage normalisation, strict loading, tolerances ----

def _answerable_set(n=10):
    return parse_questions(_doc(
        [_question(f"a{i}", company="SYNTH-A") for i in range(n)]
        + [_question("r1", company="SYNTH-A", kind="must_refuse")]
    ))


def test_quiet_abstention_blocks_precision_gate_when_missing():
    question_set = _answerable_set(10)
    answers = [_ans("a0", value="10.0", evidence=["ev-1"], derivation="c")]  # 1 correct, 9 missing
    gate = score(question_set, answers)["splits"]["dev"]["gate"]
    assert gate["refuse_everything_guard"]["passed"] is True
    assert gate["precision_gate"]["status"] == "not_passed"
    assert "9/10 answerable questions were abstained on" in gate["precision_gate"]["reason"]


def test_quiet_abstention_blocks_precision_gate_when_error():
    question_set = _answerable_set(10)
    answers = [_ans("a0", value="10.0", evidence=["ev-1"], derivation="c")]
    answers += [_ans(f"a{i}", status="error") for i in range(1, 10)]
    split = score(question_set, answers)["splits"]["dev"]
    assert split["gate"]["precision_gate"]["status"] == "not_passed"
    assert split["metrics"]["answerable_abstention_rate"] == {"numerator": 9, "denominator": 10, "value": 0.9}


def test_mixed_refused_and_missing_abstention_counts_together():
    question_set = _answerable_set(10)
    answers = [_ans("a0", value="10.0", evidence=["ev-1"], derivation="c")]
    answers += [_ans(f"a{i}", status="refused", error_code="insufficient_evidence") for i in range(1, 4)]
    # a4..a9 missing: 3 refused + 6 missing = 9 of 10 abstained.
    split = score(question_set, answers)["splits"]["dev"]
    assert split["gate"]["precision_gate"]["status"] == "not_passed"
    assert split["metrics"]["over_refusal_rate"]["numerator"] == 3
    assert split["metrics"]["answerable_abstention_rate"]["numerator"] == 9


def test_abstention_at_threshold_is_not_blocked_and_is_not_a_success_verdict():
    question_set = _answerable_set(10)
    answers = [_ans(f"a{i}", value="10.0", evidence=["ev-1"], derivation="c") for i in range(5)]
    answers += [_ans(f"a{i}", status="refused", error_code="insufficient_evidence") for i in range(5, 10)]
    answers.append(_ans("r1", status="refused", error_code="basis_mismatch"))
    gate = score(question_set, answers)["splits"]["dev"]["gate"]["precision_gate"]
    assert gate["status"] == "not_blocked"
    assert "no threshold applied" in gate["reason"]


def test_split_without_answerable_questions_still_passes_guard():
    question_set = parse_questions(_doc([
        _question("h1", split="heldout", company="SYNTH-H", kind="must_refuse"),
    ]))
    gate = score(question_set, [])["splits"]["heldout"]["gate"]
    assert gate["refuse_everything_guard"]["passed"] is True


@pytest.mark.parametrize("variant", [
    "Acme Inc.",
    "ACME, LLC",
    "  acme   corp ",
    "Ａｃｍｅ",              # fullwidth, folded by NFKC
    "Ac​me",            # zero-width space removed
    "Acme­",            # soft hyphen removed
    "Acme-Ltd",
])
def test_company_name_variants_are_detected_as_leakage(variant):
    with pytest.raises(BenchmarkError, match="more than one split"):
        parse_questions(_doc([
            _question("d1", company="Acme"),
            _question("d2", kind="must_refuse", company="Other Co"),
            _question("h1", split="heldout", company=variant),
            _question("h2", split="heldout", kind="must_refuse", company="Held Out Co"),
        ]))


def test_fullwidth_company_name_and_cased_variant_match_dev_name():
    with pytest.raises(BenchmarkError, match="more than one split"):
        parse_questions(_doc([
            _question("d1", company="SYNTH-A"),
            _question("d2", kind="must_refuse", company="SYNTH-B"),
            _question("h1", split="heldout", company="ＳＹＮＴＨ－Ａ"),
            _question("h2", split="heldout", kind="must_refuse", company="SYNTH-H"),
        ]))


def test_declared_alias_leakage_is_detected():
    with pytest.raises(BenchmarkError, match="declared alias"):
        parse_questions(_doc([
            _question("d1", company="Tata Consultancy Services", aliases=["TCS"]),
            _question("d2", kind="must_refuse", company="SYNTH-B"),
            _question("h1", split="heldout", company="TCS"),
            _question("h2", split="heldout", kind="must_refuse", company="SYNTH-H"),
        ]))


def test_undeclared_alias_is_not_detected_documented_limit():
    question_set = parse_questions(_doc([
        _question("d1", company="Tata Consultancy Services"),
        _question("d2", kind="must_refuse", company="SYNTH-B"),
        _question("h1", split="heldout", company="TCS"),
        _question("h2", split="heldout", kind="must_refuse", company="SYNTH-H"),
    ]))
    assert {q.split for q in question_set.questions} == {"dev", "heldout"}


def test_company_name_with_no_letters_or_digits_rejected():
    with pytest.raises(BenchmarkError, match="at least one letter or digit"):
        parse_questions(_doc([_question("d1", company="Inc."), _question("d2", kind="must_refuse", company="B")]))


def test_unicode_digits_rejected_in_expected_and_answer_values():
    with pytest.raises(BenchmarkError, match="ASCII decimal"):
        parse_questions(_doc([_question("d1", value="１２"), _question("d2", kind="must_refuse", company="SYNTH-B")]))
    with pytest.raises(ValueError, match="ASCII decimal"):
        SystemAnswer(question_id="q", status="answered", value="１２", unit="USD_m")


def test_answerable_requires_unit():
    doc = _doc([_question("d1"), _question("d2", kind="must_refuse", company="SYNTH-B")])
    doc["questions"][0]["expected"]["unit"] = None
    with pytest.raises(BenchmarkError, match="need expected.unit"):
        parse_questions(doc)


def test_non_utf8_file_is_clean_error(tmp_path):
    bad = tmp_path / "q.json"
    bad.write_bytes(b'{"questions": "\xff\xfe"}')
    with pytest.raises(BenchmarkError, match="not valid UTF-8"):
        load_questions(bad)


def test_deeply_nested_file_is_clean_error(tmp_path):
    deep = tmp_path / "deep.json"
    deep.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")
    with pytest.raises(BenchmarkError):
        load_questions(deep)


def test_duplicate_json_keys_rejected(tmp_path):
    dup = tmp_path / "dup.json"
    dup.write_text('{"synthetic": true, "synthetic": false, "questions": []}', encoding="utf-8")
    with pytest.raises(BenchmarkError, match="duplicate JSON key 'synthetic'"):
        load_questions(dup)


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_json_numbers_rejected(tmp_path, literal):
    path = tmp_path / "answers.json"
    path.write_text('{"answers": [{"question_id": "q", "status": "refused", '
                    f'"claims_supported": {literal}}}]}}', encoding="utf-8")
    with pytest.raises(BenchmarkError, match="non-finite"):
        load_answers(path)


def test_script_clean_errors_for_encoding_depth_duplicates_and_nan(tmp_path):
    cases = {
        "utf8.json": b'{"questions": "\xff"}',
        "deep.json": ("[" * 200000 + "]" * 200000).encode(),
        "dup.json": b'{"synthetic": true, "synthetic": true, "questions": []}',
        "nan.json": b'{"questions": [NaN]}',
    }
    for name, body in cases.items():
        path = tmp_path / name
        path.write_bytes(body)
        proc = _run("--questions", str(path), "--answers", str(ANSWERS))
        assert proc.returncode == 1, name
        assert proc.stderr.startswith("error:"), name
        assert "Traceback" not in proc.stderr, name


def _tolerance_metric(expected, tol_mode, tol_amount, answered):
    question_set = parse_questions(_doc([
        _question("t1", company="SYNTH-A", value=expected, unit="U",
                  tolerance={"mode": tol_mode, "amount": tol_amount}),
        _question("r1", company="SYNTH-A", kind="must_refuse"),
    ]))
    answers = [_ans("t1", value=answered, unit="U", evidence=["ev-1"], derivation="c")]
    return score(question_set, answers)["splits"]["dev"]["metrics"]["arithmetic_correctness"]["numerator"]


def test_zero_expected_with_relative_tolerance_requires_exact_value():
    assert _tolerance_metric("0", "relative", "0.5", "0") == 1
    assert _tolerance_metric("0", "relative", "0.5", "0.0001") == 0


def test_negative_expected_uses_absolute_magnitude_for_relative_tolerance():
    assert _tolerance_metric("-100", "relative", "0.01", "-101") == 1
    assert _tolerance_metric("-100", "relative", "0.01", "-101.1") == 0


def test_absolute_versus_relative_tolerance_on_same_value():
    assert _tolerance_metric("1000", "absolute", "5", "1004") == 1
    assert _tolerance_metric("1000", "absolute", "5", "1006") == 0
    assert _tolerance_metric("1000", "relative", "0.005", "1005") == 1
    assert _tolerance_metric("1000", "relative", "0.005", "1005.01") == 0


def test_huge_values_are_compared_exactly():
    expected = str(10 ** 150)
    limit = 10 ** 144  # relative 1e-6 of 10^150
    assert _tolerance_metric(expected, "relative", "0.000001", str(10 ** 150 + limit)) == 1
    assert _tolerance_metric(expected, "relative", "0.000001", str(10 ** 150 + limit + 1)) == 0


def test_overlong_decimal_string_rejected():
    with pytest.raises(BenchmarkError, match="longer than 200 characters"):
        parse_questions(_doc([_question("d1", value="1" + "0" * 200), _question("d2", kind="must_refuse", company="B")]))
