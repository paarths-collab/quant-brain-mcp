#!/usr/bin/env python3
"""Run the local research workspace using an authenticated MCP server."""
from __future__ import annotations

import argparse
import errno
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp_stdio import _load_config


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def endpoint(value):
    try:
        url = urlsplit(value)
        port = url.port
        if url.username or url.password or url.query or url.fragment or url.path != '/mcp':
            raise ValueError()
        local = url.scheme == 'http' and url.hostname == '127.0.0.1'
        if not local and url.scheme != 'https':
            raise ValueError()
        if not url.hostname or (local and not port):
            raise ValueError()
        return local, port
    except ValueError:
        raise ValueError('MCP endpoint must be an explicit loopback HTTP or HTTPS /mcp URL') from None


def probe(url, token):
    """Return False only for a refused loopback connection; reject all other failures."""
    payload = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
        'protocolVersion': '2025-03-26', 'capabilities': {},
        'clientInfo': {'name': 'quant-brain-web-launcher', 'version': '1.0'}}}).encode()
    request = Request(url, data=payload, method='POST', headers={
        'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
        'Accept': 'application/json, text/event-stream'})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=2) as response:
            body = response.read(65537)
            if len(body) > 65536:
                raise ValueError()
            if response.headers.get_content_type() == 'text/event-stream':
                lines = [line[5:].strip() for line in body.decode('utf-8').splitlines() if line.startswith('data:')]
                if len(lines) != 1:
                    raise ValueError()
                body = lines[0].encode()
            result = json.loads(body)
            if not isinstance(result, dict) or result.get('id') != 1:
                raise ValueError()
            details = result.get('result')
            if not isinstance(details, dict) or not isinstance(details.get('serverInfo'), dict) or details['serverInfo'].get('name') != 'mcp-quant-brain':
                raise ValueError()
            return True
    except URLError as exc:
        if not isinstance(exc, HTTPError) and getattr(exc.reason, 'errno', None) in (errno.ECONNREFUSED, 10061):
            return False
        raise RuntimeError('MCP endpoint did not pass authenticated initialization') from None
    except (ValueError, TypeError, UnicodeError, OSError):
        raise RuntimeError('MCP endpoint did not pass authenticated initialization') from None


def spawn(args, *, cwd, env, silent=False):
    kwargs = {'cwd': cwd, 'env': env, 'stdin': subprocess.DEVNULL}
    if silent:
        kwargs.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == 'posix':
        kwargs['start_new_session'] = True
    elif os.name == 'nt':
        kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(args, **kwargs)


def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == 'posix':
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=5, check=False)
        proc.wait(timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        try:
            if os.name == 'posix': os.killpg(proc.pid, signal.SIGKILL)
            else: proc.kill()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config-directory', type=Path, default=ROOT / '.quant-brain')
    parser.add_argument('--web-port', type=int, default=3000)
    args = parser.parse_args(argv)
    if not 1024 <= args.web_port <= 65535:
        parser.error('--web-port must be between 1024 and 65535')
    backend = web = None
    previous = {}
    try:
        _load_config(args.config_directory.resolve())
        token = os.environ.get('QUANT_CLIENT_TOKEN', '')
        if not token or len(token) > 1024 or any(c in token for c in '\r\n'):
            raise ValueError('Private MCP token is missing or invalid')
        url = os.environ.get('QUANT_MCP_URL') or f"http://127.0.0.1:{int(os.environ.get('PORT', '8000'))}/mcp"
        local, port = endpoint(url)
        npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
        if not npm or not (ROOT / 'web' / 'node_modules' / 'next').is_dir():
            raise ValueError('Web dependencies are missing; run npm ci in the web directory first')
        env = os.environ.copy()
        env.update(QUANT_MCP_URL=url, QUANT_WEB_CONFIG_DIR=str(args.config_directory.resolve()))
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
        if not probe(url, token):
            if not local:
                raise ValueError('Remote MCP endpoint is unavailable')
            env.update(HOST='127.0.0.1', PORT=str(port))
            backend = spawn([sys.executable, str(ROOT / 'fastmcp_server.py')], cwd=ROOT, env=env, silent=True)
            deadline = time.monotonic() + 20
            while True:
                if backend.poll() is not None:
                    raise ValueError('The local MCP server could not start')
                if probe(url, token):
                    break
                if time.monotonic() >= deadline:
                    raise ValueError('The local MCP server did not become ready')
                time.sleep(.2)
        print(f'Starting research workspace at http://127.0.0.1:{args.web_port}', flush=True)
        web = spawn([npm, 'run', 'dev', '--', '--port', str(args.web_port)], cwd=ROOT / 'web', env=env)
        while web.poll() is None:
            if backend is not None and backend.poll() is not None:
                raise ValueError('The local MCP server stopped unexpectedly')
            time.sleep(.2)
        return web.returncode or 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, RuntimeError, OSError):
        print('Unable to start the research workspace; check private configuration, dependencies and the MCP endpoint.', file=sys.stderr)
        return 1
    finally:
        stop(web)
        stop(backend)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    raise SystemExit(main())
