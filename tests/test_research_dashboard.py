from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / 'research_dashboard.py')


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
