"""Diagnostics after retirement must not initiate model or live-source work."""
import json
import pytest
from quant_brain.core.diagnostics import run_diagnostics


def test_no_model_probe_even_when_legacy_request_requested():
    def forbidden():
        pytest.fail('Legacy model probe must never run')
    result = run_diagnostics({'authentication': lambda: True, 'dependencies': lambda: True,
                              'research_request': forbidden, 'inner_mcp': forbidden,
                              'market_data': forbidden}, include_request=True)
    assert result['ok'] and result['model_provider_required'] is False
    assert result['checks'][-1]['code'] == 'legacy_runtime_retired'


def test_private_exception_content_is_not_disclosed():
    def broken():
        raise ValueError('private token and configuration')
    result = run_diagnostics({'authentication': broken, 'dependencies': lambda: True})
    assert not result['ok']
    assert 'private token' not in json.dumps(result)


def test_unconfigured_http_does_not_claim_stdio_needs_model():
    result = run_diagnostics({'authentication': lambda: False, 'dependencies': lambda: True})
    assert result['ok']
    assert result['checks'][0]['status'] == 'skipped'
    assert all(c['name'] not in {'inner_mcp', 'market_data'} for c in result['checks'])
