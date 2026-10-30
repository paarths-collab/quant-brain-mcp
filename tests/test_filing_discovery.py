from datetime import datetime, timezone
import pytest
from quant_brain.core.filing_discovery import FilingDiscovery
from quant_brain.core.company_universe import CompanyUniverse

FEED = 'https://www.bseindia.com/Data/XML/FinancialResultsFeed.aspx'
URL = 'https://www.bseindia.com/reports/report.pdf'

def feed(date='Thu, 01 Jan 2026 12:00:00 GMT', name='Demo Industries Limited', url=URL):
    return f'<rss><channel><item><title>{name} financial results</title><link>{url}</link><pubDate>{date}</pubDate></item></channel></rss>'.encode()

def test_discovery_persists_first_seen_and_refuses_missing_date(tmp_path, monkeypatch):
    service = FilingDiscovery(tmp_path/'db')
    service.configure('a','IN:123','Demo Industries Limited','IN',FEED)
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (feed(), FEED))
    first = service.discover('a','IN:123')['candidates'][0]
    second = service.discover('a','IN:123')['candidates'][0]
    assert first['first_seen_at'] == second['first_seen_at']
    assert datetime.fromisoformat(first['available_at']) >= datetime.fromisoformat(first['first_seen_at'])
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (feed(date='bad'), FEED))
    review = service.discover('a','IN:123')['needs_review'][0]
    assert review['available_at'] is None
    assert review['first_seen_at'] >= first['first_seen_at']

def test_discovery_rejects_unsafe_and_unknown_layout(tmp_path, monkeypatch):
    service = FilingDiscovery(tmp_path/'db')
    with pytest.raises(ValueError): service.configure('a','IN:123','Demo Industries Limited','IN','https://localhost/feed')
    service.configure('a','IN:123','Demo Industries Limited','IN',FEED)
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (b'<html/>', FEED))
    with pytest.raises(ValueError): service.discover('a','IN:123')
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (feed(url='https://evil.example/a'), FEED))
    assert not service.discover('a','IN:123')['candidates']

def test_universe_owner_scope_and_pagination(tmp_path):
    service = CompanyUniverse(tmp_path/'db')
    service.register('a','IN:1','Alpha Limited','IN')
    service.register('a','US:0000000002','Beta Corporation','US')
    service.register('b','IN:3','Private Limited','IN')
    result = service.search('a', limit=1)
    assert result['coverage_count'] == 2 and result['next_offset'] == 1
    assert result['issuers'][0]['ready'] is False
    assert service.search('a',query='private')['total_matches'] == 0

def test_atom_deduplicates_and_limits_entries(tmp_path, monkeypatch):
    service = FilingDiscovery(tmp_path/'db')
    service.configure('a','IN:123','Demo Industries Limited','IN',FEED)
    items = ''.join(f'<entry><title>Demo Industries Limited financial results {i}</title><link href="https://www.bseindia.com/{i}.pdf"/><published>2026-01-01T12:00:00Z</published></entry>' for i in range(40))
    body = ('<feed xmlns="http://www.w3.org/2005/Atom">' + items + '</feed>').encode()
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (body, FEED))
    out = service.discover('a','IN:123')
    assert len(out['candidates']) == 8 and out['truncated']
    assert out['entries_examined'] == 8

def test_changed_publication_is_a_new_observation(tmp_path, monkeypatch):
    service = FilingDiscovery(tmp_path/'db')
    service.configure('a','IN:123','Demo Industries Limited','IN',FEED)
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (feed(), FEED))
    first = service.discover('a','IN:123')['candidates'][0]
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (feed(date='Thu, 02 Jan 2025 12:00:00 GMT'), FEED))
    second = service.discover('a','IN:123')['candidates'][0]
    assert second['first_seen_at'] > first['first_seen_at']
    assert second['available_at'] == second['first_seen_at']

def test_atom_ignores_self_feed_and_missing_links(tmp_path, monkeypatch):
    service = FilingDiscovery(tmp_path/'db')
    service.configure('a','US:0000000001','Demo Industries Limited','US',FEED)
    body = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Demo Industries Limited financial results</title><link rel="self" href="https://www.bseindia.com/feed"/><published>2026-01-01T12:00:00Z</published></entry>
      <entry><title>Demo Industries Limited financial results</title><link/><published>2026-01-01T12:00:00Z</published></entry>
      <entry><title>Demo Industries Limited financial results</title><link rel="self" href="https://www.bseindia.com/feed"/><link rel="alternate" type="application/pdf" href="https://www.bseindia.com/report.pdf"/><published>2026-01-01T12:00:00Z</published></entry>
    </feed>'''
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (body, FEED))
    assert [x['url'] for x in service.discover('a','US:0000000001')['candidates']] == ['https://www.bseindia.com/report.pdf']

def test_canonical_entity_ids_required(tmp_path):
    service = FilingDiscovery(tmp_path/'db')
    for entity, market in [('US:12','US'), ('IN:lower','IN')]:
        with pytest.raises(ValueError):
            service.configure('a',entity,'Demo Industries Limited',market,FEED)

def test_first_observation_archives_feed_and_survives_changes_and_restart(tmp_path, monkeypatch):
    path=tmp_path/'db'
    service=FilingDiscovery(path)
    service.configure('a','IN:123','Demo Industries Limited','IN',FEED)
    original=feed()
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (original, FEED))
    first=service.discover('a','IN:123')['candidates'][0]
    body, receipt=service.retrieval.read('a','IN:123',first['publication_proof']['feed_archive_id'])
    assert body == original
    assert receipt['sha256'] == first['publication_proof']['feed_sha256']
    changed=original.replace(b'</channel>',b'<item><title>Other Corporation financial results</title><link>https://www.bseindia.com/other.pdf</link></item></channel>')
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw: (changed, FEED))
    second=FilingDiscovery(path).discover('a','IN:123')['candidates'][0]
    assert second['first_seen_at'] == first['first_seen_at']
    assert second['publication_proof'] == first['publication_proof']
    with service.store._connection() as db:
        assert db.execute('SELECT count(*) FROM filing_originals_v2 WHERE owner=?', ('a',)).fetchone()[0] == 1

def test_new_entries_share_one_feed_archive(tmp_path, monkeypatch):
    service=FilingDiscovery(tmp_path/'db')
    service.configure('a','IN:123','Demo Industries Limited','IN',FEED)
    item = feed().decode().split('<channel>')[1].split('</channel>')[0]
    body=('<rss><channel>'+item+item.replace('report.pdf','report2.pdf')+'</channel></rss>').encode()
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result',lambda *a, **kw:(body, FEED))
    entries=service.discover('a','IN:123')['candidates']
    assert len(entries)==2
    assert entries[0]['publication_proof']['feed_archive_id']==entries[1]['publication_proof']['feed_archive_id']
