"""Typed financial facts, calculation results and refusal errors; pure data, no I/O."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


Scale = Literal["ones", "thousand", "lakh", "million", "crore", "billion"]
Kind = Literal["monetary", "per_share", "count", "percent", "ratio"]
Basis = Literal["standalone", "consolidated", "not_applicable", "unspecified"]

# Multiplier that turns a value expressed in a scale into plain ones.
SCALE_FACTORS: dict[str, Decimal] = {
    "ones": Decimal(1),
    "thousand": Decimal(10) ** 3,
    "lakh": Decimal(10) ** 5,
    "million": Decimal(10) ** 6,
    "crore": Decimal(10) ** 7,
    "billion": Decimal(10) ** 9,
}

EQUATION_VERSION = "1.2"

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_FX_KEY_RE = re.compile(r"^[A-Z]{3}->[A-Z]{3}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _is_aware(value: datetime) -> bool:
    return value.tzinfo is not None and value.utcoffset() is not None


def _require_aware(value: datetime | None, name: str) -> datetime | None:
    if value is not None and not _is_aware(value):
        raise ValueError(f"{name} must be a timezone-aware datetime")
    return value


MAX_SIGNIFICANT_DIGITS = 30
MAX_ADJUSTED_EXPONENT = 30


def parse_decimal(value: Any, name: str = "value", *, bounded: bool = True) -> Decimal:
    """Accept str/int/Decimal only; floats, bools, NaN, Infinity and non-ASCII digits are refused.

    When bounded, at most 30 significant digits and an adjusted exponent within [-30, 30].
    """
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(f"{name} must be str, int or Decimal; float is rejected to avoid binary drift")
    if isinstance(value, str):
        text = value.strip()
        if not text or "_" in text:
            raise ValueError(f"{name} {value!r} is not a plain decimal number")
        if not text.isascii():
            raise ValueError(f"{name} must use ASCII digits only")
        if len(text) > 120:
            raise ValueError(f"{name} is too long to be a bounded decimal number")
        try:
            parsed = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"{name} {value!r} is not a decimal number") from None
    elif isinstance(value, int):
        if value.bit_length() > 256:
            raise ValueError(f"{name} exceeds {MAX_SIGNIFICANT_DIGITS} significant digits")
        parsed = Decimal(value)
    elif isinstance(value, Decimal):
        parsed = value
    else:
        raise ValueError(f"{name} must be str, int or Decimal, got {type(value).__name__}")
    if not parsed.is_finite():
        raise ValueError(f"{name} must be finite (NaN and Infinity are rejected)")
    if bounded:
        sign, digits, exponent = parsed.as_tuple()
        significant = digits and "".join(map(str, digits)).strip("0")
        if len(significant or "") > MAX_SIGNIFICANT_DIGITS:
            raise ValueError(f"{name} exceeds {MAX_SIGNIFICANT_DIGITS} significant digits")
        magnitude = parsed.adjusted() if parsed != 0 else exponent
        if not -MAX_ADJUSTED_EXPONENT <= magnitude <= MAX_ADJUSTED_EXPONENT:
            raise ValueError(f"{name} exponent is outside [-{MAX_ADJUSTED_EXPONENT}, {MAX_ADJUSTED_EXPONENT}]")
    return parsed


def _clean(value: str, name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{name} must not be empty or whitespace-only")
    return stripped


class FrozenDict(dict):
    """Read-only dict (still a dict for JSON/pydantic); mutation raises TypeError."""

    def _blocked(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("FrozenDict is read-only")

    __setitem__ = __delitem__ = __ior__ = _blocked
    update = pop = popitem = clear = setdefault = _blocked

    def __reduce__(self):  # copy/deepcopy/pickle without calling __setitem__
        return (FrozenDict, (dict(self),))

    def __deepcopy__(self, memo: dict) -> "FrozenDict":
        return self

    def __copy__(self) -> "FrozenDict":
        return self


class SourceSnapshot(StrictModel):
    id: str = Field(min_length=1)
    provider: str | None = None
    url: str | None = None
    retrieved_at: datetime  # when we fetched it; NOT when it became public
    published_at: datetime | None = None
    content_hash: str | None = None
    document_id: str | None = None
    rights_policy: str | None = None

    @field_validator("id")
    @classmethod
    def _id(cls, value: str) -> str:
        return _clean(value, "id")

    @field_validator("retrieved_at", "published_at")
    @classmethod
    def _aware(cls, value: datetime | None, info) -> datetime | None:
        return _require_aware(value, info.field_name)

    @field_validator("content_hash")
    @classmethod
    def _hash(cls, value: str | None) -> str | None:
        if value is not None and not _SHA256_RE.match(value):
            raise ValueError("content_hash must be a lowercase sha256 hex digest (64 chars)")
        return value

    @model_validator(mode="after")
    def _origin(self) -> "SourceSnapshot":
        if not (self.provider or self.url):
            raise ValueError("SourceSnapshot needs a provider or a url")
        return self


class FinancialFact(StrictModel):
    id: str = Field(min_length=1)
    entity_id: str = Field(min_length=1)
    security_id: str | None = None
    metric: str = Field(min_length=1)
    metric_definition: str | None = None
    value: Decimal | None = None
    missing_reason: str | None = None
    scale: Scale
    kind: Kind
    currency: str | None = None
    raw_value: str
    raw_unit: str = Field(min_length=1)
    period_start: date
    period_end: date
    period_type: Literal["duration", "instant"] = "duration"
    fiscal_convention: str | None = None
    fiscal_year: int | None = Field(default=None,ge=1900,le=2200)
    basis: Basis
    available_at: datetime | None = None
    source_id: str = Field(min_length=1)
    source_locator: str = Field(min_length=1)
    extraction_status: Literal["unverified", "verified"] = "unverified"

    @field_validator("id", "entity_id", "metric", "raw_unit", "source_id", "source_locator")
    @classmethod
    def _text(cls, value: str, info) -> str:
        return _clean(value, info.field_name)

    @field_validator("value", mode="before")
    @classmethod
    def _value(cls, value: Any) -> Decimal | None:
        return None if value is None else parse_decimal(value, "value")

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str | None) -> str | None:
        if value is not None and not _CURRENCY_RE.match(value):
            raise ValueError(f"currency {value!r} must be an uppercase ISO-4217 code such as 'INR'")
        return value

    @field_validator("available_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        return _require_aware(value, "available_at")

    @model_validator(mode="after")
    def _consistency(self) -> "FinancialFact":
        if self.value is None:
            if not (self.missing_reason and self.missing_reason.strip()):
                raise ValueError("missing_reason is required when value is None")
        else:
            if self.missing_reason is not None:
                raise ValueError("missing_reason is forbidden when value is present (a confirmed 0 is a value)")
            if not self.raw_value.strip():
                raise ValueError("raw_value is required when value is present")
            # Exactly one number in the raw text must agree with value (parentheses or a minus
            # sign mean negative); otherwise the raw text is provenance only.
            raw = _single_number(self.raw_value)
            if raw is not None and raw != self.value:
                raise ValueError(f"raw_value {self.raw_value!r} does not match value {self.value}")
        if self.period_start > self.period_end:
            raise ValueError("period_start must not be after period_end")
        if self.period_type == "instant" and self.period_start != self.period_end:
            raise ValueError("instant facts must have equal period_start and period_end")
        if self.kind in ("monetary", "per_share") and self.currency is None:
            raise ValueError("currency is required for monetary and per_share facts")
        if self.kind not in ("monetary", "per_share") and self.currency is not None:
            raise ValueError("currency is only allowed for monetary and per_share facts")
        if self.kind == "per_share" and self.scale != "ones":
            raise ValueError("per_share facts must use scale 'ones'; monetary statement scales do not apply")
        if self.kind in ("percent", "ratio") and self.scale != "ones":
            raise ValueError(f"{self.kind} facts must use scale 'ones'")
        return self


_NUMBER_RE = re.compile(r"[0-9]+(?:,[0-9]+)*(?:\.[0-9]+)?|\.[0-9]+")
_MINUS_SIGNS = tuple("-−–—‐‑‒―－﹣⁻₋⸺⸻")


def _single_number(text: str) -> Decimal | None:
    found = list(_NUMBER_RE.finditer(text))
    if len(found) != 1:
        return None
    match = found[0]
    number = Decimal(match.group().replace(",", ""))
    before, after = text[: match.start()].rstrip(), text[match.end() :].lstrip()
    negative_prefix = before[-1:] in _MINUS_SIGNS
    prefix_without_sign = before[:-1].rstrip() if negative_prefix else before
    left_paren = prefix_without_sign.endswith("(")
    right_paren = after.startswith(")")
    if left_paren != right_paren or after[:1] in _MINUS_SIGNS:
        raise ValueError("raw numeric value has ambiguous sign or parentheses")
    return -number if negative_prefix or left_paren else number


class ConversionPolicy(StrictModel):
    """Explicit FX rates only; there are no default or guessed rates."""

    fx_rates: dict[str, Decimal] = Field(default_factory=dict)  # "USD->INR": units of INR per USD
    fx_rate_source: str | None = None
    fx_rate_as_of: datetime | None = None

    @field_validator("fx_rates", mode="before")
    @classmethod
    def _rates(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        out: dict[str, Decimal] = {}
        for key, rate in value.items():
            if not isinstance(key, str) or not _FX_KEY_RE.match(key):
                raise ValueError(f"fx rate key {key!r} must look like 'USD->INR'")
            parsed = parse_decimal(rate, f"fx rate {key}")
            if parsed <= 0:
                raise ValueError(f"fx rate {key} must be positive")
            out[key] = parsed
        return out

    @field_validator("fx_rates")
    @classmethod
    def _freeze(cls, value: dict[str, Decimal]) -> dict[str, Decimal]:
        return FrozenDict(value)

    @field_validator("fx_rate_as_of")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        return _require_aware(value, "fx_rate_as_of")

    @model_validator(mode="after")
    def _provenance(self) -> "ConversionPolicy":
        if self.fx_rates and not (self.fx_rate_source and self.fx_rate_source.strip()):
            raise ValueError("fx_rate_source is required when fx_rates are given")
        if self.fx_rates and self.fx_rate_as_of is None:
            raise ValueError("fx_rate_as_of is required when fx_rates are given")
        return self


class Calculation(StrictModel):
    id: str = Field(pattern=_SHA256_RE.pattern)
    operation: str
    equation_version: str = EQUATION_VERSION
    inputs: tuple[dict[str, str | None], ...]
    value: str  # decimal string; never a float
    output_unit: str
    checks_passed: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    as_of: datetime | None = None
    conversion_policy: ConversionPolicy | None = None

    @field_validator("inputs")
    @classmethod
    def _freeze_inputs(cls, value: tuple[dict[str, str | None], ...]) -> tuple[dict[str, str | None], ...]:
        return tuple(FrozenDict(row) for row in value)

    @field_validator("value")
    @classmethod
    def _decimal_string(cls, value: str) -> str:
        parse_decimal(value, "value", bounded=False)
        return value


def jsonable(obj: Any) -> Any:
    """Recursively convert Decimal/date/datetime so error details are JSON-serializable."""
    if isinstance(obj, (Decimal, date, datetime)):
        return str(obj) if isinstance(obj, Decimal) else obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in obj]
    return obj


class FactContractError(Exception):
    """Typed refusal: the requested computation or fact cannot be produced honestly."""

    code: str = "fact_contract_error"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": jsonable(self.details)}


class BasisMismatch(FactContractError):
    code = "basis_mismatch"


class PeriodMismatch(FactContractError):
    code = "period_mismatch"


class FxRequired(FactContractError):
    code = "fx_required"


class NotAvailableAsOf(FactContractError):
    code = "not_available_as_of"


class ProviderRateLimited(FactContractError):
    code = "provider_rate_limited"


class InsufficientEvidence(FactContractError):
    code = "insufficient_evidence"


class UnitMismatch(FactContractError):
    code = "unit_mismatch"


class EntityMismatch(FactContractError):
    code = "entity_mismatch"


class ProviderAuthFailed(FactContractError):
    code = "provider_auth_failed"


class ProviderUnavailable(FactContractError):
    code = "provider_unavailable"


ERROR_CODES: tuple[str, ...] = (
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
