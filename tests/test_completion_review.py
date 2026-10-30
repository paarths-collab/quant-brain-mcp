"""Independent edge cases for discovery and recovery, using synthetic data only."""
import pytest
import os

from quant_brain.core.company_universe import CompanyUniverse
from quant_brain.core.filing_discovery import FilingDiscovery
from quant_brain.core.research_backup import create_backup, restore_backup

FEED = 'https://www.apple.com/financial-feed.xml'
ENTITY = 'US:0000320193'
NAME = 'Example Corporation'
REPORT = 'https://www.apple.com/reports/annual-report.pdf'


def discover(tmp_path, monkeypatch, body):
    service = FilingDiscovery(tmp_path / 'research.sqlite3')
    service.configure('owner', ENTITY, NAME, 'US', FEED)
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result', lambda *a, **kw: (body.encode(), FEED))
    return service.discover('owner', ENTITY)


@pytest.mark.parametrize('link', ['', '<link/>', '<link>   </link>'])
def test_missing_rss_report_link_never_becomes_feed_candidate(tmp_path, monkeypatch, link):
    result = discover(tmp_path, monkeypatch, f'''<rss><channel><item>
      <title>{NAME} annual report</title>{link}
      <pubDate>Thu, 01 Jan 2026 12:00:00 GMT</pubDate>
    </item></channel></rss>''')
    assert result['candidates'] == []


def test_atom_chooses_report_alternate_not_self_link(tmp_path, monkeypatch):
    result = discover(tmp_path, monkeypatch, f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>{NAME} annual report</title>
      <link rel="self" type="application/atom+xml" href="https://www.apple.com/entry.xml"/>
      <link rel="alternate" type="application/pdf" href="{REPORT}"/>
      <published>2026-01-01T12:00:00Z</published>
    </entry></feed>''')
    assert [item['url'] for item in result['candidates']] == [REPORT]


def test_atom_self_link_alone_is_not_a_report(tmp_path, monkeypatch):
    result = discover(tmp_path, monkeypatch, f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
      <title>{NAME} annual report</title>
      <link rel="self" type="application/atom+xml" href="https://www.apple.com/entry.xml"/>
      <published>2026-01-01T12:00:00Z</published>
    </entry></feed>''')
    assert result['candidates'] == []


@pytest.mark.parametrize('entity,market', [('US:2', 'US'), ('US:', 'US'), ('IN:', 'IN'), ('IN:bad symbol', 'IN')])
def test_catalog_rejects_ids_that_cannot_be_synced(tmp_path, entity, market):
    with pytest.raises(ValueError):
        CompanyUniverse(tmp_path / 'research.sqlite3').register('owner', entity, NAME, market)


@pytest.mark.parametrize('entity,market', [('US:2', 'US'), ('US:', 'US'), ('IN:', 'IN'), ('IN:bad symbol', 'IN')])
def test_discovery_rejects_ids_that_cannot_be_synced(tmp_path, entity, market):
    with pytest.raises(ValueError):
        FilingDiscovery(tmp_path / 'research.sqlite3').configure('owner', entity, NAME, market, FEED)


def test_backup_keeps_discovery_first_seen_and_catalog(tmp_path, monkeypatch):
    source = tmp_path / 'source.sqlite3'
    discovery = FilingDiscovery(source)
    discovery.configure('owner', ENTITY, NAME, 'US', FEED)
    CompanyUniverse(source).register('owner', ENTITY, NAME, 'US')
    body = f'''<rss><channel><item><title>{NAME} annual report</title><link>{REPORT}</link>
      <pubDate>Thu, 01 Jan 2026 12:00:00 GMT</pubDate></item></channel></rss>'''.encode()
    monkeypatch.setattr('quant_brain.core.filing_discovery.fetch_filing_result', lambda *a, **kw: (body, FEED))
    before = discovery.discover('owner', ENTITY)['candidates'][0]
    archive, restored = tmp_path / 'backup.zip', tmp_path / 'restored.sqlite3'
    create_backup(source, archive)
    restore_backup(archive, restored)
    after = FilingDiscovery(restored).discover('owner', ENTITY)['candidates'][0]
    assert after['first_seen_at'] == before['first_seen_at']
    assert CompanyUniverse(restored).search('owner')['coverage_count'] == 1
    assert CompanyUniverse(restored).search('another-owner')['coverage_count'] == 0


@pytest.mark.skipif(os.name=='nt',reason='Local PDF preprocessing requires POSIX process controls')
def test_pdf_cli_allows_selecting_pages_of_a_long_report(tmp_path, monkeypatch):
    from scripts.ops import preprocess_pdf as cli
    source = tmp_path / 'report.pdf'
    source.write_bytes(b'%PDF-synthetic')
    observed = {}

    def fake_process(body, **kwargs):
        observed.update(kwargs)
        return {'status': 'needs_review', 'original_sha256': 'synthetic',
                'ocr_candidates': [{'page': page, 'text': 'review only', 'status': 'needs_review'}
                                   for page in kwargs.get('pages', [])]}

    monkeypatch.setattr(cli, 'preprocess_pdf', fake_process)
    assert cli.main(['--input', str(source), '--output-directory', str(tmp_path / 'output'),
                     '--ocr', '--pages', '1', '3']) == 0
    assert observed['pages'] == [1, 3]
