"""Provider seam for financial facts, with a cache that keeps found, empty and failed apart.

A provider either returns facts, returns a confirmed-empty answer (it replied: no such
data), or raises ProviderRateLimited / ProviderAuthFailed / ProviderUnavailable. It never
returns facts on failure. The cache remembers which of the three happened, so a cached
failure is re-raised as the same typed error and is never mistaken for "no data", and a
cached empty answer is never reported as a failure. No network access happens here.
"""
from __future__ import annotations

import copy
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Callable, Protocol

from quant_brain.core.financial_facts import (
    FinancialFact,
    ProviderAuthFailed,
    ProviderRateLimited,
    ProviderUnavailable,
    SourceSnapshot,
)

PROVIDER_ERRORS = (ProviderRateLimited, ProviderAuthFailed, ProviderUnavailable)
# Cached failures are rebuilt from the stored code with the base class, so a provider
# subclass with its own constructor signature can never break a cache hit.
_ERROR_BY_CODE = {cls.code: cls for cls in PROVIDER_ERRORS}


def _utc_iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class FactRequest:
    """One entity/metric/period question; `as_of` is part of the identity of the request.

    The period is explicit dates: facts carry no period label, so a label could not be
    verified against what the provider returns.
    """

    entity_id: str
    metric: str
    period_start: date
    period_end: date
    as_of: datetime | None = None

    def __post_init__(self) -> None:
        for name in ("entity_id", "metric"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required")
        for name in ("period_start", "period_end"):
            value = getattr(self, name)
            if not isinstance(value, date) or isinstance(value, datetime):
                raise ValueError(f"{name} is required and must be a date")
        if self.period_start > self.period_end:
            raise ValueError("period_start must not be after period_end")
        if self.as_of is not None and (self.as_of.tzinfo is None or self.as_of.utcoffset() is None):
            raise ValueError("as_of must be a timezone-aware datetime")

    def key(self) -> tuple:
        return (
            self.entity_id, self.metric, self.period_start.isoformat(), self.period_end.isoformat(),
            _utc_iso(self.as_of),  # same instant in another offset is the same request
        )


@dataclass(frozen=True)
class ProviderResult:
    """Facts found (with the snapshots they cite) or a confirmed-empty answer with a reason."""

    facts: tuple[FinancialFact, ...] = ()
    snapshots: tuple[SourceSnapshot, ...] = ()
    empty_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "facts", tuple(self.facts))
        object.__setattr__(self, "snapshots", tuple(self.snapshots))
        if bool(self.facts) == bool(self.empty_reason and self.empty_reason.strip()):
            raise ValueError("a provider result is either facts or a confirmed-empty reason, not both or neither")
        if len({fact.id for fact in self.facts}) != len(self.facts):
            raise ValueError("provider returned duplicate fact ids")
        known = {snapshot.id for snapshot in self.snapshots}
        orphans = sorted(fact.id for fact in self.facts if fact.source_id not in known)
        if orphans:
            raise ValueError(f"provider facts cite source snapshots it did not return: {orphans}")

    @classmethod
    def found(cls, facts, snapshots) -> "ProviderResult":
        return cls(facts=tuple(facts), snapshots=tuple(snapshots))

    @classmethod
    def confirmed_empty(cls, reason: str) -> "ProviderResult":
        return cls(empty_reason=reason)

    @property
    def is_empty(self) -> bool:
        return not self.facts


class FactProvider(Protocol):
    def fetch(self, request: FactRequest) -> ProviderResult:
        """Return facts or a confirmed-empty result; raise a typed Provider* error on failure."""
        ...


@dataclass(frozen=True)
class _Entry:
    expires: float
    result: ProviderResult | None = None
    error: tuple[str, str, dict] | None = None


class FactProviderCache:
    """Thread-safe bounded LRU cache of provider outcomes, keyed by the full request.

    Default TTLs (seconds): found 900; confirmed-empty 300; failures are short so the
    provider is retried soon: rate-limited 30 (limits reset quickly, and hammering makes it
    worse), unavailable 15 (transient), auth-failed 120 (a revoked or expired credential
    will not fix itself in seconds, so retrying faster only burns quota). Failures never
    populate the found slot. The cache is shared per provider/credential: the key has no
    owner. Concurrent misses may each call the provider once; the last writer wins.
    """

    def __init__(
        self,
        *,
        max_entries: int = 1024,
        found_ttl: float = 900.0,
        empty_ttl: float = 300.0,
        rate_limited_ttl: float = 30.0,
        auth_failed_ttl: float = 120.0,
        unavailable_ttl: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self.max_entries = max_entries
        self.found_ttl = found_ttl
        self.empty_ttl = empty_ttl
        self._failure_ttls = {
            ProviderRateLimited: rate_limited_ttl,
            ProviderAuthFailed: auth_failed_ttl,
            ProviderUnavailable: unavailable_ttl,
        }
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple, _Entry] = OrderedDict()

    def failure_ttl(self, error: BaseException) -> float:
        for cls, ttl in self._failure_ttls.items():
            if isinstance(error, cls):
                return ttl
        raise TypeError(f"{type(error).__name__} is not a provider failure")

    def get(self, request: FactRequest) -> ProviderResult | None:
        """Cached result (found or confirmed empty), None on a miss; re-raises a cached failure."""
        key = request.key()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires <= self._clock():
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
        if entry.error is not None:
            code, message, details = entry.error
            raise _ERROR_BY_CODE[code](message, copy.deepcopy(details))
        return entry.result

    def put(self, request: FactRequest, result: ProviderResult) -> None:
        ttl = self.empty_ttl if result.is_empty else self.found_ttl
        self._store(request, _Entry(expires=self._clock() + ttl, result=result))

    def put_failure(self, request: FactRequest, error: BaseException) -> None:
        ttl = self.failure_ttl(error)
        code = next(cls.code for cls in PROVIDER_ERRORS if isinstance(error, cls))
        failure = (code, getattr(error, "message", str(error)), copy.deepcopy(getattr(error, "details", {})))
        self._store(request, _Entry(expires=self._clock() + ttl, error=failure))

    def _store(self, request: FactRequest, entry: _Entry) -> None:
        key = request.key()
        with self._lock:
            now = self._clock()
            for stale in [k for k, v in self._entries.items() if v.expires <= now]:
                del self._entries[stale]
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


def _mismatch(request: FactRequest, result: ProviderResult) -> str | None:
    for fact in result.facts:
        if fact.entity_id != request.entity_id or fact.metric != request.metric:
            return f"provider returned {fact.entity_id}/{fact.metric} for a request about {request.entity_id}/{request.metric}"
        if (fact.period_start, fact.period_end) != (request.period_start, request.period_end):
            return f"provider returned period {fact.period_start}..{fact.period_end} that was not requested"
    return None


def fetch_with_cache(provider: FactProvider, cache: FactProviderCache, request: FactRequest) -> ProviderResult:
    """Serve from cache or call the provider once; typed provider failures are cached and re-raised.

    Other exceptions propagate uncached. A result that does not match the request is
    treated as a provider failure (ProviderUnavailable), cached briefly and never returned.
    """
    cached = cache.get(request)
    if cached is not None:
        return cached
    try:
        result = provider.fetch(request)
    except PROVIDER_ERRORS as error:
        cache.put_failure(request, error)
        raise
    if not isinstance(result, ProviderResult):
        raise TypeError("FactProvider.fetch must return a ProviderResult")
    problem = _mismatch(request, result)
    if problem is not None:
        error = ProviderUnavailable(problem, {"entity_id": request.entity_id, "metric": request.metric})
        cache.put_failure(request, error)
        raise error
    cache.put(request, result)
    return result
