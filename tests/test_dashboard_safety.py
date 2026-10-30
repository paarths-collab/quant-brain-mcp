"""Guards must run before either single-user dashboard opens stored data."""
from pathlib import Path
import tomllib

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from quant_brain.core.dashboard_inputs import is_loopback_address, normalized_amount

ROOT = Path(__file__).resolve().parents[1]


def test_repository_config_is_local_and_private():
    config = tomllib.loads((ROOT / '.streamlit/config.toml').read_text())
    assert config['server']['address'] == '127.0.0.1'
    assert config['server']['headless'] is True
    assert config['browser']['gatherUsageStats'] is False
    assert config['client']['showErrorDetails'] == 'none'


@pytest.mark.parametrize('address', ['127.0.0.1', '127.0.0.2', '::1', 'localhost'])
def test_explicit_loopback_addresses(address):
    assert is_loopback_address(address)


@pytest.mark.parametrize('address', [None, '', '0.0.0.0', '::', '192.168.1.2', 'public.example.com'])
def test_nonlocal_and_unset_addresses_refused(address):
    assert not is_loopback_address(address)


@pytest.mark.parametrize('script', ['src/quant_brain/ui/workbench.py', 'src/quant_brain/ui/research.py'])
def test_exposed_dashboard_stops_before_database_access(script, tmp_path, monkeypatch):
    path = tmp_path / 'must-not-exist' / 'private.sqlite3'
    monkeypatch.setenv('QUANT_RESEARCH_DB', str(path))
    monkeypatch.setenv('QUANT_WORKBENCH_DB', str(path))
    get_option = st.get_option
    monkeypatch.setattr(st, 'get_option', lambda name: '0.0.0.0' if name == 'server.address' else get_option(name))
    app = AppTest.from_file(str(ROOT / script), default_timeout=15).run()
    assert not app.exception
    assert any('requires a loopback bind' in error.value for error in app.error)
    assert not app.button
    assert not path.parent.exists()


@pytest.mark.parametrize('value,scale,expected', [('450','million','450000000'), ('1.25','crore','12500000.00'), ('-2','million','-2000000'), ('10','ones','10')])
def test_amount_scaling_preserves_decimal_semantics(value, scale, expected):
    assert normalized_amount(value, scale) == expected
