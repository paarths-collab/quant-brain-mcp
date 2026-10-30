from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / 'src/quant_brain/ui/research.py')


def test_empty_dashboard_and_bad_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    app = AppTest.from_file(APP, default_timeout=15).run()
    assert not app.exception
    assert 'Load the synthetic example' in app.info[0].value
    assert len(app.tabs) == 6


def test_synthetic_example_screen_and_valuation(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    app = AppTest.from_file(APP, default_timeout=15).run()
    next(b for b in app.button if b.label == 'Load synthetic example').click().run()
    assert not app.exception
    assert any('Synthetic' in w.value for w in app.warning)
    next(b for b in app.button if b.label == 'Run screen').click().run()
    assert not app.exception
    assert len(app.session_state['screen_result']['companies']) == 2
    assert all(c['status'] == 'pass' for c in app.session_state['screen_result']['companies'])
    next(b for b in app.button if b.label == 'Compare peers').click().run()
    assert app.session_state['peer_result']['rows']
    proxy = next((c for c in app.checkbox if c.label.startswith('Use operating cash flow')), None)
    if proxy: proxy.check()
    next(b for b in app.button if b.label == 'Calculate valuation').click().run()
    assert not app.exception
    assert len(app.session_state['valuation_result']['scenarios']) == 3
    next(t for t in app.text_input if t.label == 'Screen threshold').set_value('invalid')
    next(b for b in app.button if b.label == 'Run screen').click().run()
    assert not app.exception
    assert app.error


def test_demo_thesis_and_guidance(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    app = AppTest.from_file(APP, default_timeout=15).run()
    next(b for b in app.button if b.label == 'Load synthetic example').click().run()
    next(b for b in app.button if b.label == 'Evaluate thesis').click().run()
    assert not app.exception
    assert app.session_state['thesis_result']['checkpoint']['report']['status'] in ('holding', 'breached', 'incomplete')
    for label, value in [('Period start (YYYY-MM-DD)', '2025-01-01'), ('Period end (YYYY-MM-DD)', '2025-12-31'), ('Lower bound', '1'), ('Upper bound', '100'), ('Guidance source URL', 'https://example.com/guidance'), ('Source locator', 'page 1')]:
        next(t for t in app.text_input if t.label == label).set_value(value)
    next(t for t in app.text_area if t.label == 'Guidance excerpt').set_value('Synthetic guidance for testing')
    next(b for b in app.button if b.label == 'Record guidance').click().run()
    assert not app.exception
    assert any('Guidance recorded' in s.value for s in app.success)
    next(b for b in app.button if b.label == 'Review guidance').click().run()
    assert app.session_state['guidance_result']['entries']


def test_historical_cutoff_survives_actions(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    app = AppTest.from_file(APP, default_timeout=15).run()
    next(b for b in app.button if b.label == 'Load synthetic example').click().run()
    cutoff = '2025-03-01T00:00:00Z'
    next(t for t in app.text_input if t.label == 'As of (timezone required)').set_value(cutoff)
    next(b for b in app.button if b.label == 'Run screen').click().run()
    assert not app.exception
    assert next(t for t in app.text_input if t.label == 'As of (timezone required)').value == cutoff
    row = app.session_state['screen_result']['companies'][0]['criteria'][0]
    assert row['period_end'] == '2024-12-31'
    assert row['value'] == '410000000'


def test_configure_sources_and_read_health(tmp_path, monkeypatch):
    import base64
    import json
    from quant_brain.core.filing_monitor import FilingMonitor
    from scripts.demos.demo_filing_reliability import synthetic_body, ENTITY, ASOF, ACCESSION, URLS
    path = tmp_path / 'research.sqlite3'
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(path))
    FilingMonitor(path).ingest_company_filings('local-research', [dict(market='US', entity_id=ENTITY,
        entity_name='Synthetic Demo Corporation', content_base64=base64.b64encode(synthetic_body()).decode(),
        accession=ACCESSION)], ASOF)
    app = AppTest.from_file(APP, default_timeout=15).run()
    source = dict(market='US', entity_id=ENTITY, entity_name='Synthetic Demo Corporation', url=URLS[1],
                  accession=ACCESSION, expected_period_end='2025-03-31', available_at='2025-05-02T04:00:00Z')
    next(t for t in app.text_area if t.label == 'Official report sources (JSON list)').set_value(json.dumps([source]))
    next(b for b in app.button if b.label == 'Save official report sources').click().run()
    assert not app.exception
    assert len(app.session_state['filing_result']['documents']) == 1
    next(b for b in app.button if b.label == 'Show source health and reported periods').click().run()
    assert not app.exception
    assert app.session_state['filing_result']['latest_reported_period'] == '2025-03-31'
    assert app.session_state['filing_result']['last_check'] is None


def test_discovery_can_register_an_issuer_before_financials_exist(tmp_path,monkeypatch):
    from quant_brain.core.filing_monitor import FilingMonitor
    db=tmp_path/'research.sqlite3'
    monkeypatch.setenv('QUANT_RESEARCH_DB',str(db))
    app=AppTest.from_file(APP,default_timeout=15).run()
    next(x for x in app.text_input if x.label=='Discovery issuer ID').set_value('IN:DEMO')
    next(x for x in app.text_input if x.label=='Discovery company name').set_value('Demo Corporation Limited')
    next(x for x in app.text_input if x.label=='Official RSS or Atom URL').set_value('https://www.infosys.com/investors/reports/feed.xml')
    next(x for x in app.button if x.label=='Save discovery feed').click().run()
    assert not app.exception
    assert next(x for x in app.selectbox if x.label=='Company').value=='IN:DEMO'
    status=FilingMonitor(db).search_companies('local-research')
    assert status['coverage_count']==1 and status['stored_facts_ready_count']==0
    next(x for x in app.button if x.label=='Show database and worker health').click().run()
    assert not app.exception
    assert app.session_state['filing_result']['model_provider_required'] is False


def test_official_directory_registration_does_not_invent_financial_coverage(tmp_path,monkeypatch):
    from quant_brain.core.company_universe import CompanyUniverse
    db=tmp_path/'research.sqlite3'
    monkeypatch.setenv('QUANT_RESEARCH_DB',str(db))
    monkeypatch.setattr(CompanyUniverse,'lookup_listed_companies',lambda *a,**kw:{'issuers':[
        dict(entity_id='IN:DEMO',entity_name='Demo Corporation Limited',market='IN',tickers=['DEMO'],registered=False)],
        'total_matches':1,'status':'cached','warning':None})
    app=AppTest.from_file(APP,default_timeout=15).run()
    next(x for x in app.button if x.label=='Search official listings').click().run()
    next(x for x in app.multiselect if x.label=='Add listed issuers to this research catalog').set_value(['IN:DEMO']).run()
    next(x for x in app.button if x.label=='Register selected issuers').click().run()
    assert not app.exception
    status=CompanyUniverse(db).search('local-research')
    assert status['coverage_count']==1 and status['stored_facts_ready_count']==0


def test_invalid_as_of_is_sanitized_and_stops_actions(tmp_path, monkeypatch):
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    app = AppTest.from_file(APP, default_timeout=15).run()
    next(t for t in app.text_input if t.label == 'As of (timezone required)').set_value('not-a-date/private/path').run()
    assert not app.exception
    assert any('valid as-of timestamp' in error.value for error in app.error)
    assert all('private/path' not in error.value for error in app.error)
    assert not app.tabs


def test_dashboard_million_threshold_is_normalized_before_evaluation(tmp_path, monkeypatch):
    import copy
    import json
    from quant_brain.core.fact_store import FactStore
    from quant_brain.core.fact_service import FactService
    from quant_brain.core.thesis_service import ThesisService

    db = tmp_path / 'research.sqlite3'
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(db))
    fixture = json.loads((Path(__file__).resolve().parents[1] / 'examples/thesis-watch.json').read_text())
    revenue = [copy.deepcopy(row) for row in fixture['facts'] if row['fact']['id'] in ('demo-revenue-2022', 'demo-revenue-2023')]
    for row, value in zip(revenue, ('500', '100')):
        row['fact'].update(value=value, raw_value=value, scale='million', currency='USD', raw_unit='synthetic USD million')
        FactService(FactStore(db)).record_fact('local-research', **row)
    app = AppTest.from_file(APP, default_timeout=15).run()
    next(t for t in app.text_input if t.label == 'Thesis title').set_value('Minimum revenue')
    next(t for t in app.text_area if t.label == 'Hypothesis').set_value('Synthetic revenue remains above the user threshold')
    next(t for t in app.text_input if t.label == 'Threshold').set_value('450').run()
    assert next(t for t in app.selectbox if t.label == 'Threshold scale').value == 'million'
    assert any('450,000,000 USD ones' in caption.value for caption in app.caption)
    next(b for b in app.button if b.label == 'Register thesis').click().run()
    assert not app.exception
    saved = ThesisService(db).list_theses('local-research')['theses'][0]
    definition = ThesisService(db).get_thesis('local-research', saved['id'])['thesis']
    assert definition['assumptions'][0]['threshold'] == '450000000'
    next(b for b in app.button if b.label == 'Evaluate thesis').click().run()
    assert not app.exception
    result = app.session_state['thesis_result']['checkpoint']['report']
    assert result['status'] == 'breached'
    assert result['assumptions'][0]['value'] == '100000000'


def test_valuation_amounts_are_converted_from_display_scale(tmp_path, monkeypatch):
    from quant_brain.core.research_analytics import ResearchAnalytics

    monkeypatch.setenv('QUANT_RESEARCH_DB', str(tmp_path / 'research.sqlite3'))
    captured = {}
    original = ResearchAnalytics.valuation_scenarios
    def calculate(self, *args, **kwargs):
        captured['shares'], captured['debt'], captured['market_cap'] = args[3], args[4], args[7]
        return original(self, *args, **kwargs)
    monkeypatch.setattr(ResearchAnalytics, 'valuation_scenarios', calculate)
    app = AppTest.from_file(APP, default_timeout=15).run()
    next(b for b in app.button if b.label == 'Load synthetic example').click().run()
    next(t for t in app.text_input if t.label == 'Shares outstanding (count)').set_value('2')
    app.selectbox(key='valuation_shares_scale').set_value('million')
    app.selectbox(key='valuation_money_scale').set_value('million')
    next(t for t in app.text_input if t.label.startswith('Net debt (')).set_value('20')
    next(t for t in app.text_input if t.label.startswith('Market cap (')).set_value('450').run()
    assert any('20,000,000 USD ones' in caption.value for caption in app.caption)
    next(b for b in app.button if b.label == 'Calculate valuation').click().run()
    assert not app.exception
    assert captured == {'shares': '2000000', 'debt': '20000000', 'market_cap': '450000000'}
