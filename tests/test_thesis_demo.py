import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/demos/demo_thesis_watch.py'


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
        result = run('--url', url, '--allow-synthetic-writes', env=env)
        assert result.returncode != 0
        assert 'secret' not in result.stderr and 'password' not in result.stderr


def test_wrong_token_failure_is_sanitized():
    env = os.environ.copy()
    env['QUANT_CLIENT_TOKEN'] = 'sensitive-wrong-token'
    result = run('--url', 'http://127.0.0.1:1/mcp', '--allow-synthetic-writes', env=env)
    assert result.returncode != 0
    assert 'sensitive-wrong-token' not in result.stderr
    assert 'Traceback' not in result.stderr


def test_remote_requires_explicit_write_opt_in_before_connecting(monkeypatch, capsys):
    from scripts.demos import demo_research_desk, demo_thesis_watch
    monkeypatch.setenv('QUANT_CLIENT_TOKEN', 'synthetic-test-token')
    called = []
    async def remote(*args, **kwargs):
        called.append(True)
        raise AssertionError('remote must not be called')
    for module in (demo_research_desk, demo_thesis_watch):
        monkeypatch.setattr(module, 'remote', remote)
        monkeypatch.setattr(sys, 'argv', [module.__file__, '--url', 'http://127.0.0.1:8000/mcp'])
        assert module.main() == 1
        assert '--allow-synthetic-writes' in capsys.readouterr().err
    assert not called


def test_remote_research_demo_never_registers_synthetic_watch(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    import httpx
    import mcp
    import mcp.client.streamable_http
    from scripts.demos import demo_research_desk as demo

    names = []
    class Context:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return None
    class Session(Context):
        async def initialize(self): pass
        async def call_tool(self, name, arguments):
            names.append(name)
            value = {'ok': True}
            if name == 'get_company_financials':
                value['rows'] = [{'fact': {'id':'revenue', 'metric':'revenue', 'period_end':'2025-03-31'}},
                                 {'fact': {'id':'cash', 'metric':'operating_cash_flow', 'period_end':'2024-12-31'}}]
            if name == 'create_thesis': value['thesis'] = {'id':'synthetic-thesis'}
            if name == 'ingest_company_filings': value['thesis_updates'] = [{'status':'breached'}]
            return SimpleNamespace(isError=False, structuredContent=value)
    @asynccontextmanager
    async def transport(*args, **kwargs):
        yield None, None, None
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: Context())
    monkeypatch.setattr(mcp, 'ClientSession', lambda *args: Session())
    monkeypatch.setattr(mcp.client.streamable_http, 'streamable_http_client', transport)
    result = asyncio.run(demo.remote('http://127.0.0.1:8000/mcp', 'synthetic-token', allow_synthetic_writes=True))
    assert result['thesis']
    assert 'ingest_company_filings' in names
    assert 'watch_company_filings' not in names
    assert 'poll_filing_watches' not in names
