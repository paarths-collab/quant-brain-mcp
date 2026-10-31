#!/usr/bin/env python3
"""Check distribution contents and optionally exercise the installed MCP package."""
from __future__ import annotations

import argparse
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import zipfile


FORBIDDEN = {'tests', 'scripts', 'docs', '.agents', '.github', '.quant-brain',
             'node_modules', 'web', 'config', 'deploy', '__pycache__'}


def verify_archive(path: Path) -> None:
    if path.suffix == '.whl':
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
        required = {'quant_brain/mcp/http.py', 'quant_brain/mcp/stdio.py',
                    'quant_brain/cli/filing_worker.py', 'quant_brain/resources/mcp-instructions.md'}
        assert required <= names, 'Wheel is missing application modules or resources'
    elif path.name.endswith('.tar.gz'):
        with tarfile.open(path, 'r:gz') as archive:
            names = {'/'.join(PurePosixPath(item.name).parts[1:]) for item in archive.getmembers()}
        required = {'pyproject.toml', 'LICENSE', 'src/quant_brain/mcp/http.py',
                    'src/quant_brain/resources/mcp-instructions.md', 'requirements/base.lock'}
        assert required <= names, 'Source distribution is missing application or dependency files'
    else:
        raise ValueError('Expected a wheel or source tar.gz distribution')
    for name in names:
        parts = PurePosixPath(name).parts
        assert not PurePosixPath(name).is_absolute() and '..' not in parts, 'Unsafe archive path'
        assert not (set(parts) & FORBIDDEN), f'Non-runtime content in distribution: {name}'
        assert not any(part in {'.env', 'auth.json', 'credentials.json'} or
                       part.endswith(('.sqlite3', '.pem', '.key', '.log', '.pyc')) for part in parts), name


INSTALLED_CHECK = r'''
import asyncio, json, os
from importlib.resources import files
from pathlib import Path
import quant_brain
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from starlette.testclient import TestClient

source = Path(os.environ['QUANT_SOURCE_ROOT']).resolve()
assert not Path(quant_brain.__file__).resolve().is_relative_to(source), 'Test is importing the checkout, not the installed wheel'
assert 'model-independent' in files('quant_brain.resources').joinpath('mcp-instructions.md').read_text()
from quant_brain.mcp.http import app
with TestClient(app) as client:
    assert client.get('/health').status_code == 200
    assert client.post('/mcp', json={}).status_code == 503

async def check():
    import sys
    params = StdioServerParameters(command=sys.executable, args=['-m', 'quant_brain.mcp.stdio'],
                                   cwd=os.getcwd(), env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            result = await session.initialize()
            assert 'model-independent' in result.instructions
            tools = await session.list_tools()
            assert len(tools.tools) == 66
            status = await session.call_tool('get_system_status', {})
            assert not status.isError
            data = status.structuredContent or json.loads(status.content[0].text)
            assert data['model_provider_required'] is False
asyncio.run(check())
print('Installed wheel passed: resources, HTTP authentication, 66 stdio tools and worker health.')
'''


def verify_installed() -> None:
    import os

    with TemporaryDirectory(prefix='quant-brain-distribution-') as directory:
        env = {**os.environ, 'QUANT_SOURCE_ROOT': str(Path(__file__).resolve().parents[2]),
               'QUANT_RESEARCH_DB': str(Path(directory) / 'research.sqlite3'),
               'QUANT_RESEARCH_ENABLED': '0', 'QUANT_THESIS_ENABLED': '1',
               'QUANT_STDIO_OWNER': 'distribution-check', 'MCP_API_KEYS': '',
               'DATABASE_URL': '', 'QUANT_TELEMETRY_ENABLED': '0'}
        subprocess.run([sys.executable, '-c', INSTALLED_CHECK], cwd=directory, env=env,
                       check=True, timeout=120)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', nargs='+', type=Path)
    parser.add_argument('--installed', action='store_true', help='Also verify the installed wheel outside the source checkout')
    args = parser.parse_args()
    try:
        for path in args.archives:
            verify_archive(path)
        if args.installed:
            verify_installed()
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Distribution verification failed: {exc}\n')
    print(f'Verified {len(args.archives)} distribution archives.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
