#!/usr/bin/env python3
"""Supervise authenticated MCP and private loopback SearXNG for disposable tests."""
from pathlib import Path
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


def search_configuration(directory):
    path = Path(directory) / 'search-settings.json'
    settings = {'use_default_settings': {'engines': {'keep_only': ['bing', 'brave', 'duckduckgo', 'wikipedia']}},
        'server': {'secret_key': secrets.token_hex(32), 'limiter': False, 'image_proxy': False},
        'search': {'formats': ['json'], 'safe_search': 1},
        'outgoing': {'request_timeout': 5, 'max_request_timeout': 8}}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as file:
        json.dump(settings, file)
    return path


def main():
    from quant_brain.core.http_security import load_api_keys
    if not load_api_keys():
        raise SystemExit('Refusing hosted startup without MCP bearer authentication')
    state = ROOT / '.hosted-test'
    source = Path(os.getenv('QUANT_SEARCH_SOURCE', str(state / 'searxng')))
    search_python = Path(os.getenv('QUANT_SEARCH_PYTHON', str(state / 'search-env/bin/python')))
    endpoint = urlsplit(os.getenv('QUANT_SEARXNG_URL', 'http://127.0.0.1:8888'))
    if endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1' or not endpoint.port or endpoint.path not in ('','/') or endpoint.username or endpoint.query or endpoint.fragment:
        raise SystemExit('Search must use a literal IPv4 loopback endpoint with a port')
    if not source.is_dir() or not search_python.is_file():
        raise SystemExit('Run the isolated hosted test build first')
    stopping = False
    def stop(*_):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    children = []
    with tempfile.TemporaryDirectory(prefix='quant-brain-hosted-test-') as directory:
        settings = search_configuration(directory)
        # The search process gets no MCP keys, provider credentials or owner state.
        env = {key: os.environ[key] for key in ('PATH','LANG','SSL_CERT_FILE','SSL_CERT_DIR') if key in os.environ}
        env.update(PYTHONPATH=str(source), SEARXNG_SETTINGS_PATH=str(settings), HOME=directory,
                   SEARXNG_DATA_PATH=str(Path(directory)/'search-data'),
                   GITHUB_REPOSITORY='searxng/searxng',
                   GITHUB_REF_NAME='ffa88e3ba3ade64185d5754c839cdf5a80708c4a')
        command = [str(search_python), '-m', 'granian', '--interface', 'wsgi', '--host', '127.0.0.1',
                   '--port', str(endpoint.port), '--workers', '1', '--blocking-threads', '2',
                   '--runtime-threads', '1', '--runtime-blocking-threads', '2', '--no-access-log', 'searx.webapp:app']
        search = subprocess.Popen(command, cwd=source, env=env, start_new_session=True)
        children.append(search)
        api_env = {**os.environ, 'HOST':os.getenv('HOST','0.0.0.0'), 'QUANT_WEB_ENABLED':'1',
                   'QUANT_SEARXNG_URL':f'http://127.0.0.1:{endpoint.port}',
                   'QUANT_RESEARCH_DB':str(Path(directory)/'synthetic-test.sqlite3'),
                   'QUANT_TELEMETRY_ENABLED':'0', 'OPENBLAS_NUM_THREADS':'1', 'NUMBA_NUM_THREADS':'1'}
        # Start the API even if search is degraded: its explicit fallbacks remain usable.
        api = subprocess.Popen([sys.executable, '-m', 'quant_brain.mcp.http'], cwd=ROOT,
                               env=api_env, start_new_session=True)
        children.append(api)
        print('Disposable test started: bearer-protected MCP, loopback search, ephemeral research state.', flush=True)
        try:
            while not stopping:
                if api.poll() is not None:
                    return api.returncode or 1
                if search.poll() is not None:
                    print('Loopback search stopped; MCP discovery fallbacks remain active.', flush=True)
                    search = subprocess.Popen(command, cwd=source, env=env, start_new_session=True)
                    children.append(search)
                    # Bounded restart budget; do not spin indefinitely on bad builds/config.
                    if len(children) >= 5:
                        break
                time.sleep(1)
        finally:
            for child in children:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGTERM)
            deadline = time.monotonic() + 15
            for child in children:
                try:
                    child.wait(timeout=max(0.1, deadline-time.monotonic()))
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
        return 0 if stopping else 1


if __name__ == '__main__':
    raise SystemExit(main())
