"""Model-free configuration diagnostics; never execute research or reveal secrets."""
from __future__ import annotations

import importlib.util
from quant_brain.core.http_security import load_api_keys


def _authentication():
    return bool(load_api_keys())


def _dependencies():
    return all(importlib.util.find_spec(name) is not None for name in ('mcp', 'pydantic', 'pandas'))


def run_diagnostics(probes=None, *, include_request=False):
    """Local checks only. The legacy include_request option cannot execute a model."""
    active = {'authentication': _authentication, 'dependencies': _dependencies, **(probes or {})}
    checks = []
    for name in ('authentication', 'dependencies'):
        try:
            available = bool(active[name]())
            checks.append({'name': name, 'status': 'ok' if available else 'skipped' if name == 'authentication' else 'failed',
                           'code': 'ok' if available else 'not_configured',
                           'detail': ('HTTP bearer authentication configured' if available else 'HTTP bearer authentication unconfigured; local stdio is separate') if name == 'authentication' else 'Deterministic package dependencies checked'})
        except Exception:
            checks.append({'name': name, 'status': 'failed', 'code': 'configuration_invalid',
                           'detail': 'Configuration check failed; inspect private local settings'})
    if include_request:
        checks.append({'name': 'research_request', 'status': 'skipped', 'code': 'legacy_runtime_retired',
                       'detail': 'Embedded model execution is retired; no job was started'})
    return {'model_provider_required': False, 'checks': checks,
            'ok': all(item['status'] != 'failed' for item in checks),
            'summary': 'Local configuration only; source access and client journeys are not verified'}
