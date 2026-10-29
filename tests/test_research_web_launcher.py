import io
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from scripts import start_research_web as launcher


@pytest.mark.parametrize('url', ['http://example.com/mcp', 'http://127.0.0.1:8000/mcp?token=x', 'https://u:p@example.com/mcp', 'file:///mcp'])
def test_endpoint_rejects_unsafe_urls(url):
    with pytest.raises(ValueError): launcher.endpoint(url)


def test_probe_requires_authenticated_expected_mcp_identity(monkeypatch):
    class Response:
        headers = type('Headers', (), {'get_content_type': lambda self: 'application/json'})()
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return json.dumps({'id': 1, 'result': {'serverInfo': {'name': 'mcp-quant-brain'}}}).encode()
    class Opener:
        def open(self, req, timeout):
            assert req.get_header('Authorization') == 'Bearer synthetic-token'
            return Response()
    monkeypatch.setattr(launcher, 'build_opener', lambda *a: Opener())
    assert launcher.probe('http://127.0.0.1:8000/mcp', 'synthetic-token')
    monkeypatch.setattr(Response, 'read', lambda self, limit: b'{"id":1,"result":{"serverInfo":{"name":"unrelated"}}}')
    with pytest.raises(RuntimeError): launcher.probe('http://127.0.0.1:8000/mcp', 'synthetic-token')
    def denied(self, req, timeout): raise HTTPError(req.full_url, 401, 'no', {}, io.BytesIO())
    monkeypatch.setattr(Opener, 'open', denied)
    with pytest.raises(RuntimeError): launcher.probe('http://127.0.0.1:8000/mcp', 'synthetic-token')


def test_runner_reuses_server_and_only_stops_owned_web(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(launcher, '_load_config', lambda _: None)
    monkeypatch.setenv('QUANT_CLIENT_TOKEN', 'synthetic-secret')
    monkeypatch.setenv('QUANT_MCP_URL', 'http://127.0.0.1:8000/mcp')
    monkeypatch.setattr(launcher, 'probe', lambda *a: True)
    monkeypatch.setattr(launcher.shutil, 'which', lambda _: '/synthetic/npm')
    monkeypatch.setattr(Path, 'is_dir', lambda _: True)
    class Web:
        returncode = 0
        def poll(self): return 0
    created, stopped = [], []
    def spawn(args, **kwargs):
        created.append(args)
        return Web()
    monkeypatch.setattr(launcher, 'spawn', spawn)
    monkeypatch.setattr(launcher, 'stop', lambda process: stopped.append(process))
    assert launcher.main(['--config-directory', str(tmp_path)]) == 0
    assert len(created) == 1 and 'npm' in created[0][0]
    assert stopped[0] is not None and stopped[1] is None
    captured = capsys.readouterr()
    assert 'synthetic-secret' not in captured.out + captured.err


def test_runner_rejects_occupied_unrelated_backend_without_spawning(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, '_load_config', lambda _: None)
    monkeypatch.setenv('QUANT_CLIENT_TOKEN', 'synthetic-secret')
    monkeypatch.setenv('QUANT_MCP_URL', 'http://127.0.0.1:8000/mcp')
    monkeypatch.setattr(launcher.shutil, 'which', lambda _: '/synthetic/npm')
    monkeypatch.setattr(Path, 'is_dir', lambda _: True)
    monkeypatch.setattr(launcher, 'probe', lambda *a: (_ for _ in ()).throw(RuntimeError('unrelated')))
    monkeypatch.setattr(launcher, 'spawn', lambda *a, **k: pytest.fail('must not spawn'))
    assert launcher.main(['--config-directory', str(tmp_path)]) == 1


def test_runner_starts_and_cleans_up_only_its_own_backend(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, '_load_config', lambda _: None)
    monkeypatch.setenv('QUANT_CLIENT_TOKEN', 'synthetic-secret')
    monkeypatch.setenv('QUANT_MCP_URL', 'http://127.0.0.1:8000/mcp')
    monkeypatch.setattr(launcher.shutil, 'which', lambda _: '/synthetic/npm')
    monkeypatch.setattr(Path, 'is_dir', lambda _: True)
    checks = iter([False, True])
    monkeypatch.setattr(launcher, 'probe', lambda *a: next(checks))
    class Process:
        def __init__(self, running): self.running = running; self.returncode = 0
        def poll(self): return None if self.running else 0
    backend, web = Process(True), Process(False)
    processes = iter([backend, web])
    monkeypatch.setattr(launcher, 'spawn', lambda *a, **k: next(processes))
    stopped = []
    monkeypatch.setattr(launcher, 'stop', lambda process: stopped.append(process))
    assert launcher.main(['--config-directory', str(tmp_path)]) == 0
    assert stopped == [web, backend]
