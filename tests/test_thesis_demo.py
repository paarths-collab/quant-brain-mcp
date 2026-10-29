import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/demo_thesis_watch.py'


def run(*args, env=None):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], cwd=ROOT, text=True, capture_output=True, env=env)


def test_demo_and_evidence_export(tmp_path):
    output = tmp_path / 'evidence.json'
    db = tmp_path / 'demo.sqlite'
    result = run('--db', db, '--output', output)
    assert result.returncode == 0, result.stderr
    assert 'SYNTHETIC DEMO:ACME' in result.stdout
    bundle = json.loads(output.read_text())
    assert [c['report']['status'] for c in bundle['checkpoints']] == ['holding', 'breached', 'holding', 'incomplete']
    assert len(bundle['retrieved']['checkpoints']) == 4
    assert db.exists()
    old = output.read_bytes()
    assert run('--output', output).returncode != 0
    assert output.read_bytes() == old


def test_default_is_temporary():
    result = run()
    assert result.returncode == 0
    assert 'became unknown' in result.stdout


def test_remote_rejects_unsafe_urls_and_missing_token():
    env = os.environ.copy()
    env.pop('QUANT_CLIENT_TOKEN', None)
    for url in ['http://example.com/mcp', 'https://user:password@example.com/mcp', 'https://example.com/mcp?token=secret', 'https://example.com/mcp#secret', 'https://example.com/mcp']:
        result = run('--url', url, env=env)
        assert result.returncode != 0
        assert 'secret' not in result.stderr and 'password' not in result.stderr


def test_wrong_token_failure_is_sanitized():
    env = os.environ.copy()
    env['QUANT_CLIENT_TOKEN'] = 'sensitive-wrong-token'
    result = run('--url', 'http://127.0.0.1:1/mcp', env=env)
    assert result.returncode != 0
    assert 'sensitive-wrong-token' not in result.stderr
    assert 'Traceback' not in result.stderr
