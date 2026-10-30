"""Schema, loader and scorer for a human-adjudicated financial-fact benchmark.

Questions and their expected answers, required evidence and refusal codes are
adjudicated before any model run and supplied as a file. This module validates
that file, validates one system's answers against it, and scores the answers
with explicit numerators and denominators. It does not write questions, call a
model, fetch data, or contain any real company data.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from quant_brain.core.financial_facts import ERROR_CODES

METRIC_VERSION = "1.1"
SPLITS: tuple[str, ...] = ("dev", "heldout", "release")
# A split whose answerable questions are abstained on (refused, error or missing)
# above this share is blocked by the precision gate.
BLANKET_REFUSAL_THRESHOLD = 0.5
MAX_DECIMAL_CHARS = 200
# Precision large enough that subtraction and multiplication of two capped decimals is exact.
_DECIMAL_CONTEXT_PREC = 500

# ASCII digits only: \d would accept other Unicode digits such as fullwidth ones.
_PLAIN_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?")
_CORPORATE_SUFFIXES = frozenset({
    "inc", "incorporated", "corp", "corporation", "ltd", "limited", "plc", "pvt", "private", "llc",
})


class BenchmarkError(ValueError):
    """Raised for any question or answer file that cannot be loaded or scored."""


def _plain_decimal(value: str, field: str, *, non_negative: bool = False) -> str:
    if not _PLAIN_DECIMAL.fullmatch(value):
        raise ValueError(f"{field} must be a plain ASCII decimal string such as '120.5', got {value!r}")
    if len(value) > MAX_DECIMAL_CHARS:
        raise ValueError(f"{field} is longer than {MAX_DECIMAL_CHARS} characters")
    if non_negative and value.startswith("-"):
        raise ValueError(f"{field} must not be negative")
    return value


def _company_key(name: str) -> str:
    """Normalise a company name for the leakage check.

    NFKC folds fullwidth and compatibility forms; format characters (zero-width
    spaces, soft hyphens, BOMs) are removed; the result is casefolded; every
    run of non-word characters becomes one space; trailing corporate suffixes
    are dropped. Unlisted aliases such as 'TCS' for 'Tata Consultancy Services'
    are NOT detected unless the question declares them in ``aliases``.
    """
    text = unicodedata.normalize("NFKC", name)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = re.sub(r"[\W_]+", " ", text.casefold()).split()
    while text and text[-1] in _CORPORATE_SUFFIXES:
        text.pop()
    return " ".join(text)


def _unique_nonempty(values: list[str], field: str) -> list[str]:
    if any(not item.strip() for item in values):
        raise ValueError(f"{field} must not contain empty ids")
    if len(set(values)) != len(values):
        raise ValueError(f"{field} must not contain duplicates")
    return values


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Tolerance(_Strict):
    mode: Literal["absolute", "relative"]
    amount: str

    @field_validator("amount")
    @classmethod
    def _amount(cls, value: str) -> str:
        return _plain_decimal(value, "tolerance.amount", non_negative=True)


class Expected(_Strict):
    value: str | None = None
    unit: str | None = None
    tolerance: Tolerance | None = None
    expected_error_code: str | None = None
    required_evidence_ids: list[str] = Field(default_factory=list)
    # Descriptive metadata for reviewers; the scorer does not grade definitions.
    acceptable_definitions: list[str] = Field(default_factory=list)

    @field_validator("value")
    @classmethod
    def _value(cls, value: str | None) -> str | None:
        return None if value is None else _plain_decimal(value, "expected.value")

    @field_validator("expected_error_code")
    @classmethod
    def _code(cls, value: str | None) -> str | None:
        if value is not None and value not in ERROR_CODES:
            raise ValueError(f"expected.expected_error_code {value!r} is not in ERROR_CODES")
        return value

    @field_validator("required_evidence_ids", "acceptable_definitions")
    @classmethod
    def _lists(cls, values: list[str], info: Any) -> list[str]:
        return _unique_nonempty(values, f"expected.{info.field_name}")


class Adjudication(_Strict):
    reviewers: list[str] = Field(min_length=1)
    disagreement: bool
    note: str = ""

    @field_validator("reviewers")
    @classmethod
    def _reviewers(cls, values: list[str]) -> list[str]:
        for reviewer in values:
            if not reviewer.strip():
                raise ValueError("adjudication.reviewers must not contain empty names")
            if "@" in reviewer:
                raise ValueError("adjudication.reviewers must be names or ids, not email addresses")
        return values


class BenchmarkQuestion(_Strict):
    id: str = Field(min_length=1)
    split: Literal["dev", "heldout", "release"]
    company: str = Field(min_length=1)
    # Other names for the same company. Every alias joins the one-split-per-company check.
    aliases: list[str] = Field(default_factory=list)
    periods: list[str] = Field(min_length=1)
    question: str = Field(min_length=1)
    kind: Literal["answerable", "must_refuse"]
    expected: Expected
    adjudication: Adjudication

    @field_validator("company")
    @classmethod
    def _company(cls, value: str) -> str:
        if not _company_key(value):
            raise ValueError("company must contain at least one letter or digit")
        return value

    @field_validator("aliases")
    @classmethod
    def _aliases(cls, values: list[str]) -> list[str]:
        for alias in values:
            if not _company_key(alias):
                raise ValueError("aliases must each contain at least one letter or digit")
        return values

    @model_validator(mode="after")
    def _kind_rules(self) -> BenchmarkQuestion:
        exp = self.expected
        if self.kind == "answerable":
            if exp.value is None:
                raise ValueError("answerable questions need expected.value")
            if exp.unit is None:
                raise ValueError("answerable questions with a numeric expected.value need expected.unit")
            if exp.tolerance is None:
                raise ValueError("answerable questions need expected.tolerance")
            if exp.expected_error_code is not None:
                raise ValueError("answerable questions must not set expected.expected_error_code")
            if not exp.required_evidence_ids:
                raise ValueError("answerable questions need at least one required_evidence_id")
        else:
            if exp.value is not None or exp.unit is not None or exp.tolerance is not None:
                raise ValueError("must_refuse questions must not set expected value, unit or tolerance")
            if exp.expected_error_code is None:
                raise ValueError("must_refuse questions need expected.expected_error_code")
        return self


class SystemAnswer(_Strict):
    question_id: str = Field(min_length=1)
    status: Literal["answered", "refused", "error"]
    value: str | None = None
    unit: str | None = None
    error_code: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    derivation_calculation_id: str | None = None
    claims_supported: bool | None = None

    @field_validator("value")
    @classmethod
    def _value(cls, value: str | None) -> str | None:
        return None if value is None else _plain_decimal(value, "value")

    @field_validator("error_code")
    @classmethod
    def _code(cls, value: str | None) -> str | None:
        if value is not None and value not in ERROR_CODES:
            raise ValueError(f"error_code {value!r} is not in ERROR_CODES")
        return value

    @model_validator(mode="after")
    def _status_rules(self) -> SystemAnswer:
        if self.status == "answered" and self.value is None:
            raise ValueError("answered status needs a value")
        if self.status != "answered" and self.value is not None:
            raise ValueError(f"{self.status} status must not carry a value")
        if self.status == "answered" and self.error_code is not None:
            raise ValueError("answered status must not carry an error_code")
        if self.status != "answered" and self.claims_supported is not None:
            raise ValueError("claims_supported is only meaningful for answered status")
        return self


@dataclass(frozen=True)
class QuestionSet:
    synthetic: bool
    note: str
    questions: tuple[BenchmarkQuestion, ...]


@dataclass(frozen=True)
class AnswerSet:
    system: str | None
    answers: tuple[SystemAnswer, ...]


def _format_validation(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "record"
        parts.append(f"{location}: {err['msg']}")
    return "; ".join(parts)


def _check_structure(questions: list[BenchmarkQuestion]) -> None:
    seen: set[str] = set()
    for question in questions:
        if question.id in seen:
            raise BenchmarkError(f"duplicate question id {question.id!r}")
        seen.add(question.id)

    present = {question.split for question in questions}
    for split in SPLITS:
        if split in present and not any(
            q.split == split and q.kind == "must_refuse" for q in questions
        ):
            raise BenchmarkError(f"split {split!r} has no must_refuse question")

    # Every name a question declares (company plus aliases) maps to the splits it appears in.
    splits_by_name: dict[str, dict[str, list[str]]] = {}
    for question in questions:
        for name in [question.company, *question.aliases]:
            bucket = splits_by_name.setdefault(_company_key(name), {})
            bucket.setdefault(question.split, [])
            if question.id not in bucket[question.split]:
                bucket[question.split].append(question.id)
    for key, buckets in splits_by_name.items():
        if len(buckets) > 1:
            where = ", ".join(
                f"{split} ({', '.join(ids)})" for split, ids in sorted(buckets.items())
            )
            raise BenchmarkError(
                f"company {key!r} (matched on normalised company name or declared alias) "
                f"appears in more than one split, which leaks held-out data: {where}. "
                "Hold out whole companies. Undeclared aliases are not detected."
            )


def parse_questions(data: Any) -> QuestionSet:
    """Validate an already-decoded question file and return a QuestionSet."""
    if not isinstance(data, Mapping):
        raise BenchmarkError("question file must be a JSON object")
    unknown = set(data) - {"synthetic", "note", "questions"}
    if unknown:
        raise BenchmarkError(f"question file has unknown keys: {sorted(unknown)}")
    synthetic = data.get("synthetic", False)
    if not isinstance(synthetic, bool):
        raise BenchmarkError("synthetic must be true or false")
    note = data.get("note", "")
    if not isinstance(note, str):
        raise BenchmarkError("note must be a string")
    raw = data.get("questions")
    if not isinstance(raw, list) or not raw:
        raise BenchmarkError("questions must be a non-empty list")

    questions: list[BenchmarkQuestion] = []
    for index, item in enumerate(raw):
        try:
            questions.append(BenchmarkQuestion.model_validate(item))
        except ValidationError as exc:
            raise BenchmarkError(f"questions[{index}]: {_format_validation(exc)}") from None
    _check_structure(questions)
    return QuestionSet(synthetic=synthetic, note=note, questions=tuple(questions))


def parse_answers(data: Any) -> AnswerSet:
    """Validate an already-decoded answer file and return an AnswerSet."""
    if not isinstance(data, Mapping):
        raise BenchmarkError("answer file must be a JSON object")
    unknown = set(data) - {"system", "answers"}
    if unknown:
        raise BenchmarkError(f"answer file has unknown keys: {sorted(unknown)}")
    system = data.get("system")
    if system is not None and not isinstance(system, str):
        raise BenchmarkError("system must be a string")
    raw = data.get("answers")
    if not isinstance(raw, list):
        raise BenchmarkError("answers must be a list")
    answers: list[SystemAnswer] = []
    for index, item in enumerate(raw):
        try:
            answers.append(SystemAnswer.model_validate(item))
        except ValidationError as exc:
            raise BenchmarkError(f"answers[{index}]: {_format_validation(exc)}") from None
    return AnswerSet(system=system, answers=tuple(answers))


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number {name} is not allowed")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _load_json(path: Path | str) -> Any:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise BenchmarkError(f"cannot read {path}: {exc.strerror or exc}") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BenchmarkError(f"{path} is not valid UTF-8: {exc.reason} at byte {exc.start}") from None
    try:
        return json.loads(
            text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys,
        )
    except json.JSONDecodeError as exc:
        raise BenchmarkError(f"{path} is not valid JSON: {exc}") from None
    except RecursionError:
        raise BenchmarkError(f"{path} is nested too deeply to load") from None
    except ValueError as exc:
        raise BenchmarkError(f"{path} is not acceptable JSON: {exc}") from None


def load_questions(path: Path | str) -> QuestionSet:
    """Load and validate a question file. Raises BenchmarkError on any problem."""
    return parse_questions(_load_json(path))


def load_answers(path: Path | str) -> AnswerSet:
    """Load and validate an answer file. Raises BenchmarkError on any problem."""
    return parse_answers(_load_json(path))


def _matches(question: BenchmarkQuestion, answer: SystemAnswer | None) -> bool:
    """True when an answered value is within tolerance and carries the expected unit."""
    if answer is None or answer.status != "answered":
        return False
    exp = question.expected
    if exp.unit is not None and answer.unit != exp.unit:
        return False
    with localcontext(Context(prec=_DECIMAL_CONTEXT_PREC)):
        expected = Decimal(exp.value)
        actual = Decimal(answer.value)
        tolerance = Decimal(exp.tolerance.amount)
        limit = tolerance if exp.tolerance.mode == "absolute" else tolerance * abs(expected)
        return abs(actual - expected) <= limit


def _metric(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "value": round(numerator / denominator, 4) if denominator else None,
    }


def _gate(
    answerable: int,
    correct: int,
    abstained: int,
    precision: tuple[int, int],
) -> dict[str, Any]:
    """Blanket-refusal checks for one split.

    ``precision_gate`` status values:
    - ``not_passed``: blocked by the abstention rule or by the guard.
    - ``not_blocked``: no blanket-abstention rule fired. This is NOT a success verdict;
      the scorer sets no precision threshold.
    - ``undetermined``: nothing was answered, so precision is undefined.
    """
    if answerable == 0:
        guard = {"passed": True, "reason": "no answerable questions in this split"}
    elif correct > 0:
        guard = {"passed": True, "reason": f"{correct} answerable question(s) answered correctly"}
    else:
        guard = {
            "passed": False,
            "reason": (
                f"0 of {answerable} answerable questions answered correctly; a system that "
                "refuses or misses everything cannot pass"
            ),
        }

    precision_num, precision_den = precision
    if answerable and abstained > BLANKET_REFUSAL_THRESHOLD * answerable:
        precision_gate = {
            "status": "not_passed",
            "reason": (
                f"{abstained}/{answerable} answerable questions were abstained on (refused, "
                f"error or missing), above the {BLANKET_REFUSAL_THRESHOLD} threshold: blanket "
                "abstention does not pass"
            ),
        }
    elif not guard["passed"]:
        precision_gate = {"status": "not_passed", "reason": "refuse_everything_guard failed"}
    elif precision_den == 0:
        precision_gate = {"status": "undetermined", "reason": "no answered questions in this split"}
    else:
        precision_gate = {
            "status": "not_blocked",
            "reason": (
                f"no blanket-abstention rule fired; precision {precision_num}/{precision_den} "
                "is reported with no threshold applied by this scorer"
            ),
        }
    return {"refuse_everything_guard": guard, "precision_gate": precision_gate}


def _score_split(questions: list[BenchmarkQuestion], answers: dict[str, SystemAnswer]) -> dict[str, Any]:
    def status(question: BenchmarkQuestion) -> str:
        return answers[question.id].status if question.id in answers else "missing"

    answerable = [q for q in questions if q.kind == "answerable"]
    refusable = [q for q in questions if q.kind == "must_refuse"]
    answered_answerable = [q for q in answerable if status(q) == "answered"]
    answered_all = [q for q in questions if status(q) == "answered"]
    correct = [q for q in answered_answerable if _matches(q, answers.get(q.id))]
    refused_answerable = [q for q in answerable if status(q) == "refused"]
    refused_correctly = [
        q for q in refusable
        if status(q) == "refused" and answers[q.id].error_code == q.expected.expected_error_code
    ]

    required_total = 0
    required_cited = 0
    for question in questions:
        required = set(question.expected.required_evidence_ids)
        if not required:
            continue
        required_total += len(required)
        answer = answers.get(question.id)
        # Missing and error answers cite nothing, so their required evidence stays unmatched.
        if answer is not None and answer.status in ("answered", "refused"):
            required_cited += len(required & set(answer.evidence_ids))

    unsupported = [q for q in answered_all if answers[q.id].derivation_calculation_id is None]
    supported = [q for q in answered_all if answers[q.id].claims_supported is True]
    unassessed = [q for q in answered_all if answers[q.id].claims_supported is None]

    statuses = [status(q) for q in questions]
    metrics = {
        "arithmetic_correctness": _metric(len(correct), len(answered_answerable)),
        "compatible_fact_precision": _metric(len(correct), len(answered_all)),
        "required_evidence_recall": _metric(required_cited, required_total),
        "correct_refusal": _metric(len(refused_correctly), len(refusable)),
        "over_refusal_rate": _metric(len(refused_answerable), len(answerable)),
        "answerable_abstention_rate": _metric(len(answerable) - len(answered_answerable), len(answerable)),
        "useful_answer_coverage": _metric(len(correct), len(answerable)),
        "unsupported_numeric_conclusions": _metric(len(unsupported), len(answered_all)),
        "supported_claim_rate": _metric(len(supported), len(answered_all)),
    }
    gate = _gate(
        answerable=len(answerable),
        correct=len(correct),
        abstained=len(answerable) - len(answered_answerable),
        precision=(len(correct), len(answered_all)),
    )
    return {
        "questions": len(questions),
        "answerable": len(answerable),
        "must_refuse": len(refusable),
        "unanswered": {
            "missing": statuses.count("missing"),
            "error": statuses.count("error"),
        },
        "claims_unassessed": len(unassessed),
        "adjudication_disagreements": [q.id for q in questions if q.adjudication.disagreement],
        "metrics": metrics,
        "gate": gate,
    }


def score(question_set: QuestionSet, answers: Iterable[SystemAnswer]) -> dict[str, Any]:
    """Score one system's answers against a question set.

    Every question is scored. A question with no answer is treated as no answer and
    counts against coverage and recall. Results are reported per split, never pooled.
    Every metric carries its numerator and denominator; a zero denominator yields None.
    """
    by_id = {question.id: question for question in question_set.questions}
    indexed: dict[str, SystemAnswer] = {}
    for answer in answers:
        if answer.question_id not in by_id:
            raise BenchmarkError(f"answer references unknown question id {answer.question_id!r}")
        if answer.question_id in indexed:
            raise BenchmarkError(f"duplicate answer for question id {answer.question_id!r}")
        indexed[answer.question_id] = answer

    splits: dict[str, Any] = {}
    for split in SPLITS:
        subset = [q for q in question_set.questions if q.split == split]
        if subset:
            splits[split] = _score_split(subset, indexed)
    return {
        "metric_version": METRIC_VERSION,
        "synthetic": question_set.synthetic,
        "splits": splits,
    }
