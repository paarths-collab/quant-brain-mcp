"""Legacy setup commands cannot start login or model execution."""
import os
import subprocess
import sys

import pytest

from quant_brain.cli.research import main


@pytest.mark.parametrize('command', ['login', 'check', 'diagnose'])
def test_legacy_commands_retire_without_process_or_profile_changes(command, tmp_path, monkeypatch, capsys):
    profile = tmp_path / 'profile'
    monkeypatch.setenv('QUANT_CODEX_HOME', 'synthetic-original')
    monkeypatch.setenv('CODEX_HOME', 'synthetic-parent')
    monkeypatch.setattr(subprocess, 'run', lambda *a, **k: pytest.fail('subprocess executed'))
    before = dict(os.environ)
    assert main([command, '--codex-home', str(profile), '--device-auth', '--include-request', '--json']) == 1
    assert 'legacy_runtime_retired' in capsys.readouterr().out
    assert dict(os.environ) == before
    assert not profile.exists()
    assert 'openai_codex' not in sys.modules
