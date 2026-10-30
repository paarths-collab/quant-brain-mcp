"""Fact provider cache: found, empty and failed outcomes stay distinct (fakes only, no network)."""
from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone

import pytest

from quant_brain.core.fact_provider import FactProviderCache, FactRequest, ProviderResult, fetch_with_cache
from quant_brain.core.fact_service import FactService
from quant_brain.core.fact_store import FactStore
from quant_brain.core.financial_facts import (
    FinancialFact,
    InsufficientEvidence,
    ProviderAuthFailed,
    ProviderRateLimited,
    ProviderUnavailable,
    SourceSnapshot,
)

UTC = timezone.utc
FY25 = (date(2024, 4, 1), date(2025, 3, 31))


def make_snapshot(sid="s1"):
    return SourceSnapshot(id=sid, provider="fake", retrieved_at=datetime(2025, 5, 1, tzinfo=UTC))


def make_fact(fid="f1", entity="TCS.NS", metric="revenue", **kw):
    base = dict(
        id=fid, entity_id=entity, metric=metric, value="100", scale="crore", kind="monetary",
        currency="INR", raw_value="100", raw_unit="INR crore", period_start=FY25[0], period_end=FY25[1],
        basis="consolidated", source_id="s1", source_locator="p1",
    )
    base.update(kw)
    return FinancialFact(**base)


def request(**kw):
    base = dict(entity_id="TCS.NS", metric="revenue", period_start=FY25[0], period_end=FY25[1])
    base.update(kw)
    return FactRequest(**base)


class FakeProvider:
    """Plays back scripted outcomes: a ProviderResult is returned, an exception is raised."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def fetch(self, req):
        self.calls += 1
        outcome = self.outcomes[min(self.calls, len(self.outcomes)) - 1]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


FOUND = ProviderResult.found([make_fact()], [make_snapshot()])
EMPTY = ProviderResult.confirmed_empty("no filing for that period")


def test_request_validation():
    with pytest.raises(TypeError):
        FactRequest(entity_id="TCS.NS", metric="revenue")  # the period is required
    with pytest.raises(TypeError):
        FactRequest(entity_id="TCS.NS", metric="revenue", period_label="FY25")  # labels are not accepted
    with pytest.raises(ValueError):
        FactRequest("TCS.NS", "revenue", None, FY25[1])
    with pytest.raises(ValueError):
        FactRequest("TCS.NS", "revenue", FY25[1], FY25[0])
    with pytest.raises(ValueError):
        FactRequest("TCS.NS", "revenue", *FY25, as_of=datetime(2025, 6, 1))
    with pytest.raises(AttributeError):
        request().metric = "x"  # frozen


def test_result_must_be_facts_xor_reason_and_cite_returned_snapshots():
    with pytest.raises(ValueError):
        ProviderResult()
    with pytest.raises(ValueError):
        ProviderResult(facts=(make_fact(),), snapshots=(make_snapshot(),), empty_reason="x")
    with pytest.raises(ValueError):
        ProviderResult.found([make_fact()], [])  # fact cites s1 which was not returned
    with pytest.raises(ValueError):
        ProviderResult.confirmed_empty("  ")


def test_found_is_cached():
    provider, cache = FakeProvider(FOUND), FactProviderCache()
    assert fetch_with_cache(provider, cache, request()) is FOUND
    assert fetch_with_cache(provider, cache, request()) is FOUND
    assert provider.calls == 1


@pytest.mark.parametrize("error", [
    ProviderRateLimited("slow down", {"retry_after": 30}),
    ProviderAuthFailed("credential revoked", {"provider": "fake"}),
    ProviderUnavailable("503 from upstream"),
])
def test_cached_failure_is_reraised_as_same_typed_error_never_empty(error):
    provider, cache = FakeProvider(error, FOUND), FactProviderCache()
    with pytest.raises(type(error)) as first:
        fetch_with_cache(provider, cache, request())
    with pytest.raises(type(error)) as second:  # served from cache, provider not called again
        fetch_with_cache(provider, cache, request())
    assert provider.calls == 1
    assert second.value.to_dict() == first.value.to_dict() == error.to_dict()
    assert second.value is not first.value  # a fresh exception, same type and payload
    assert len(cache) == 1
    with pytest.raises(type(error)):
        cache.get(request())  # a direct lookup raises; it never returns an empty ProviderResult


def test_cached_empty_is_returned_not_raised():
    provider, cache = FakeProvider(EMPTY, FOUND), FactProviderCache()
    first = fetch_with_cache(provider, cache, request())
    again = fetch_with_cache(provider, cache, request())
    assert first.is_empty and again.is_empty and again.empty_reason == "no filing for that period"
    assert provider.calls == 1


def test_failure_ttl_expiry_retries_and_success_replaces_failure():
    clock = Clock()
    cache = FactProviderCache(clock=clock, auth_failed_ttl=60)
    provider = FakeProvider(ProviderAuthFailed("expired"), FOUND)
    with pytest.raises(ProviderAuthFailed):
        fetch_with_cache(provider, cache, request())
    clock.now += 59
    with pytest.raises(ProviderAuthFailed):
        fetch_with_cache(provider, cache, request())
    assert provider.calls == 1
    clock.now += 2  # failure expired -> provider is retried
    assert fetch_with_cache(provider, cache, request()) is FOUND
    assert provider.calls == 2
    assert fetch_with_cache(provider, cache, request()) is FOUND  # success replaced the failure
    assert provider.calls == 2


def test_ttl_ordering_and_expiry_of_found_and_empty():
    clock = Clock()
    cache = FactProviderCache(clock=clock)
    assert cache.found_ttl > cache.empty_ttl > max(
        cache.failure_ttl(ProviderRateLimited("x")), cache.failure_ttl(ProviderAuthFailed("x")),
        cache.failure_ttl(ProviderUnavailable("x")),
    )
    assert cache.failure_ttl(ProviderRateLimited("x")) < cache.failure_ttl(ProviderAuthFailed("x"))
    provider = FakeProvider(EMPTY, FOUND)
    assert fetch_with_cache(provider, cache, request()).is_empty
    clock.now += cache.empty_ttl + 1
    assert not fetch_with_cache(provider, cache, request()).is_empty  # empty expired, provider asked again
    assert provider.calls == 2


def test_cached_failure_from_subclass_with_different_constructor_is_reraised_as_base():
    class TenantRevoked(ProviderAuthFailed):
        def __init__(self, tenant):
            super().__init__("tenant revoked", {"tenant": tenant})

    provider, cache = FakeProvider(TenantRevoked("acme"), FOUND), FactProviderCache()
    with pytest.raises(TenantRevoked):
        fetch_with_cache(provider, cache, request())
    with pytest.raises(ProviderAuthFailed) as cached:  # must not be a TypeError from the subclass __init__
        fetch_with_cache(provider, cache, request())
    assert provider.calls == 1
    assert cached.value.code == "provider_auth_failed"
    assert cached.value.message == "tenant revoked" and cached.value.details == {"tenant": "acme"}


def test_failure_never_populates_found():
    cache = FactProviderCache()
    cache.put_failure(request(), ProviderUnavailable("down"))
    with pytest.raises(ProviderUnavailable):
        cache.get(request())
    with pytest.raises(TypeError):
        cache.put_failure(request(), InsufficientEvidence("not a provider failure"))


def test_as_of_is_part_of_the_key():
    cache = FactProviderCache()
    provider = FakeProvider(FOUND)
    t1 = datetime(2025, 6, 1, tzinfo=UTC)
    t1_ist = t1.astimezone(timezone(timedelta(hours=5, minutes=30)))
    fetch_with_cache(provider, cache, request(as_of=t1))
    fetch_with_cache(provider, cache, request(as_of=t1_ist))  # same instant, same key
    assert provider.calls == 1
    fetch_with_cache(provider, cache, request(as_of=t1 + timedelta(days=1)))
    fetch_with_cache(provider, cache, request())  # no as_of is a different request
    assert provider.calls == 3


def test_bounds_evict_least_recently_used():
    cache = FactProviderCache(max_entries=3)
    for metric in ("a", "b", "c"):
        cache.put(request(metric=metric), FOUND)
    cache.get(request(metric="a"))  # a is now most recent
    cache.put(request(metric="d"), FOUND)
    assert len(cache) == 3
    assert cache.get(request(metric="b")) is None  # least recently used was evicted
    assert cache.get(request(metric="a")) is FOUND
    with pytest.raises(ValueError):
        FactProviderCache(max_entries=0)


def test_expired_entries_are_purged_on_write():
    clock = Clock()
    cache = FactProviderCache(max_entries=10, clock=clock, found_ttl=10)
    cache.put(request(metric="a"), FOUND)
    clock.now += 11
    cache.put(request(metric="b"), FOUND)
    assert len(cache) == 1


def test_thread_safety_and_bound_under_contention():
    cache = FactProviderCache(max_entries=8)
    errors: list[BaseException] = []

    class Mixed:
        def fetch(self, req):
            n = int(req.metric[1:])
            if n % 3 == 0:
                raise ProviderRateLimited("limited")
            if n % 3 == 1:
                return EMPTY
            return ProviderResult.found([make_fact(metric=req.metric)], [make_snapshot()])

    provider = Mixed()

    def worker(seed):
        try:
            for i in range(200):
                req = request(metric=f"m{(seed * 7 + i) % 40}")
                try:
                    result = fetch_with_cache(provider, cache, req)
                    assert result.is_empty == (int(req.metric[1:]) % 3 == 1)
                except ProviderRateLimited:
                    assert int(req.metric[1:]) % 3 == 0
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(s,)) for s in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(cache) <= 8


def test_non_typed_exception_propagates_uncached():
    cache = FactProviderCache()
    provider = FakeProvider(RuntimeError("bug"), FOUND)
    with pytest.raises(RuntimeError):
        fetch_with_cache(provider, cache, request())
    assert len(cache) == 0
    assert fetch_with_cache(provider, cache, request()) is FOUND


def test_provider_result_for_another_entity_is_a_failure_not_data():
    wrong = ProviderResult.found([make_fact(entity="INFY.NS")], [make_snapshot()])
    cache = FactProviderCache()
    provider = FakeProvider(wrong)
    with pytest.raises(ProviderUnavailable):
        fetch_with_cache(provider, cache, request())
    with pytest.raises(ProviderUnavailable):  # cached as a failure
        fetch_with_cache(provider, cache, request())
    assert provider.calls == 1


def test_revoked_credential_is_typed_failure_and_store_holds_no_fact(tmp_path):
    store = FactStore(tmp_path / "facts.sqlite3")
    provider = FakeProvider(ProviderAuthFailed("token revoked"))
    service = FactService(store=store, provider=provider, cache=FactProviderCache())
    for _ in range(2):  # second call is served from the cached failure
        with pytest.raises(ProviderAuthFailed) as raised:
            service.fetch_fact("alice", request())
        assert raised.value.code == "provider_auth_failed"
    assert provider.calls == 1
    assert store.list_facts("alice") == []
    assert store.get_fact("alice", "f1") is None
