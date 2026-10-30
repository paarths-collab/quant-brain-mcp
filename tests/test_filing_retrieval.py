import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from quant_brain.core.fact_store import FactStoreError
from quant_brain.core.filing_fetch import FilingAuthError, FilingHTTPError
from quant_brain.core.filing_retrieval import RetrievalError, RetrievalService
from quant_brain.core.financial_facts import ProviderUnavailable

URL = "https://www.sec.gov/Archives/example.xml"
ALT = "https://www.microsoft.com/reports/example.xml"


def test_retry_then_second_route_and_original_archive(tmp_path, monkeypatch):
    calls = []
    def fetch(url, *, deadline):
        calls.append(url)
        if url == URL:
            raise FilingHTTPError(503, "0")
        return b"original bytes", url
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", fetch)
    service = RetrievalService(tmp_path / "db")
    body, receipt = service.retrieve("owner", "entity", [URL, ALT])
    assert calls == [URL, URL, ALT]
    assert body == b"original bytes" and not receipt["stale"]
    assert [x["outcome"] for x in receipt["attempts"]] == ["transient", "transient", "success"]
    assert service.read("owner", "entity", receipt["archive_id"])[0] == body
    with pytest.raises(KeyError):
        service.read("other", "entity", receipt["archive_id"])
    with pytest.raises(KeyError):
        service.read("owner", "other", receipt["archive_id"])


def test_stale_is_explicit_context_scoped_and_age_bounded(tmp_path, monkeypatch):
    service = RetrievalService(tmp_path / "db")
    recent = datetime.now(timezone.utc) - timedelta(hours=2)
    service.archive("owner", "entity", b"old", URL, recent.isoformat())
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **k: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr("quant_brain.core.filing_retrieval.time.sleep", lambda _: None)
    with pytest.raises(RetrievalError):
        service.retrieve("owner", "entity", [URL], allow_stale=True, max_age_hours=1)
    with pytest.raises(RetrievalError):
        service.retrieve("owner", "other", [URL], allow_stale=True)
    with pytest.raises(RetrievalError):
        service.retrieve("owner", "entity", [ALT], allow_stale=True)
    body, receipt = service.retrieve("owner", "entity", [URL], allow_stale=True, max_age_hours=3)
    assert body == b"old" and receipt["stale"]
    assert datetime.fromisoformat(receipt["retrieved_at"]) == recent


def test_conflicting_documents_are_immutable_and_corruption_fails_closed(tmp_path):
    path = tmp_path / "db"
    service = RetrievalService(path)
    when = datetime.now(timezone.utc).isoformat()
    a = service.archive("owner", "entity", b"first", URL, when)
    b = service.archive("owner", "entity", b"second", URL, when)
    assert a != b and service.read("owner", "entity", a)[0] == b"first"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE filing_originals_v2 SET body=? WHERE id=?", (b"tampered", a))
    with pytest.raises(FactStoreError):
        service.read("owner", "entity", a)


def test_403_aborts_without_retry_alternate_or_cache(tmp_path, monkeypatch):
    service = RetrievalService(tmp_path / "db")
    service.archive("owner", "entity", b"cached", URL)
    calls = []
    def fetch(url, **kw):
        calls.append(url)
        raise FilingAuthError(403)
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", fetch)
    with pytest.raises(FilingAuthError) as exc:
        service.retrieve("owner", "entity", [URL, ALT], allow_stale=True)
    assert calls == [URL] and exc.value.attempts[0]["status"] == 403


def test_deadline_and_retry_after_are_bounded(tmp_path, monkeypatch):
    service = RetrievalService(tmp_path / "db")
    monkeypatch.setattr(service, "MAX_SECONDS", 0)
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **kw: pytest.fail("deadline exceeded"))
    with pytest.raises(RetrievalError) as exc:
        service.retrieve("owner", "entity", [URL])
    assert exc.value.attempts == []
    assert service._delay("999999") is None


@pytest.mark.parametrize("url", ["https://127.0.0.1/x", "https://sec.gov.evil.test/x", "https://sec.gov/x?a=1", "https://u:p@sec.gov/x", "http://sec.gov/x"])
def test_invalid_urls_rejected_before_fetch(tmp_path, monkeypatch, url):
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **k: pytest.fail("unsafe request"))
    with pytest.raises(ValueError):
        RetrievalService(tmp_path / "db").retrieve("owner", "entity", [url])


def test_deduplicated_original_advances_last_success_and_cache(tmp_path, monkeypatch):
    service = RetrievalService(tmp_path / "db")
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    first = service.archive("owner", "entity", b"same", URL, old.isoformat())
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda url, **kw: (b"same", url))
    for _ in range(25):
        _, fresh = service.retrieve("owner", "entity", [URL])
        assert fresh["archive_id"] == first
    _, stored = service.read("owner", "entity", first)
    assert datetime.fromisoformat(stored["first_retrieved_at"]) == old
    assert stored["retrieved_at"] == fresh["retrieved_at"]
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **k: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr("quant_brain.core.filing_retrieval.time.sleep", lambda _: None)
    _, cached = service.retrieve("owner", "entity", [URL], allow_stale=True, max_age_hours=1)
    assert cached["stale"] and cached["retrieved_at"] == fresh["retrieved_at"]
    with sqlite3.connect(tmp_path / "db") as db:
        assert db.execute("SELECT COUNT(*) FROM filing_originals_v2").fetchone()[0] == 1


def test_upload_claiming_official_url_cannot_poison_cache(tmp_path, monkeypatch):
    service = RetrievalService(tmp_path / "db")
    archive = service.archive("owner", "entity", b"upload", URL, origin="uploaded_filing")
    assert service.read("owner", "entity", archive)[1]["source_kind"] == "uploaded_filing"
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **k: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr("quant_brain.core.filing_retrieval.time.sleep", lambda _: None)
    with pytest.raises(RetrievalError):
        service.retrieve("owner", "entity", [URL], allow_stale=True)


def test_corrupt_verification_timestamp_fails_closed(tmp_path):
    path = tmp_path / "db"
    service = RetrievalService(path)
    archive = service.archive("owner", "entity", b"data", URL)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE filing_originals_v2 SET retrieved_at=? WHERE id=?", ("2099-01-01T00:00:00+00:00", archive))
    with pytest.raises(FactStoreError):
        service.read("owner", "entity", archive)
    with pytest.raises(FactStoreError):
        service.archive("owner", "entity", b"data", URL)


def test_redirect_provenance_retained_for_cache(tmp_path, monkeypatch):
    service = RetrievalService(tmp_path / "db")
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **k: (b"body", ALT))
    _, fresh = service.retrieve("owner", "entity", [URL])
    assert service.read("owner", "entity", fresh["archive_id"])[1]["final_url"] == ALT
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", lambda *a, **k: (_ for _ in ()).throw(ProviderUnavailable("offline")))
    monkeypatch.setattr("quant_brain.core.filing_retrieval.time.sleep", lambda _: None)
    _, cached = service.retrieve("owner", "entity", [URL], allow_stale=True)
    assert cached["final_url"] == ALT


def test_retry_after_above_cap_does_not_retry_early(tmp_path, monkeypatch):
    calls = []
    def fetch(url, **kw):
        calls.append(url)
        raise FilingHTTPError(429, "120")
    monkeypatch.setattr("quant_brain.core.filing_retrieval.fetch_filing_result", fetch)
    with pytest.raises(RetrievalError):
        RetrievalService(tmp_path / "db").retrieve("owner", "entity", [URL])
    assert calls == [URL]


def test_exact_reviewed_issuer_host_only():
    from quant_brain.core.filing_fetch import allowed_filing_url
    assert allowed_filing_url("https://microsoft.gcs-web.com/node/33951/html")
    assert not allowed_filing_url("https://other.gcs-web.com/node/33951/html")
    assert not allowed_filing_url("https://evil.microsoft.gcs-web.com/node/33951/html")
