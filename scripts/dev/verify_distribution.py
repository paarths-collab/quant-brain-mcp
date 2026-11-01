#!/usr/bin/env python3
"""Verify the exact private release bytes and exercise installed MCP transports."""
from __future__ import annotations

import argparse
from email.parser import Parser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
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
                    'quant_brain/cli/filing_worker.py', 'quant_brain/resources/mcp-instructions.md',
                    'quant_brain/resources/tool-catalog.json', 'quant_brain/core/web_research.py',
                    'quant_brain/ui/research_inspector.py', 'quant_brain/cli/search_setup.py',
                    'quant_brain/resources/search-compose.yml', 'quant_brain/resources/search-settings.yml'}
        assert required <= names, 'Wheel is missing application modules or resources'
    elif path.name.endswith('.tar.gz'):
        with tarfile.open(path, 'r:gz') as archive:
            members = archive.getmembers()
            assert all(item.isfile() or item.isdir() for item in members), 'Unsafe source archive member'
            assert len({PurePosixPath(item.name).parts[0] for item in members}) == 1, 'Source archive needs one root'
            assert all(not PurePosixPath(item.name).is_absolute() and '..' not in PurePosixPath(item.name).parts
                       for item in members), 'Unsafe archive path'
            names = {'/'.join(PurePosixPath(item.name).parts[1:]) for item in members}
        required = {'pyproject.toml', 'LICENSE', 'src/quant_brain/mcp/http.py',
                    'src/quant_brain/resources/mcp-instructions.md',
                    'src/quant_brain/resources/tool-catalog.json', 'requirements/base.lock',
                    'requirements/desk.lock', 'requirements/pdf.lock', 'requirements/build.txt',
                    'src/quant_brain/resources/search-compose.yml', 'src/quant_brain/resources/search-settings.yml',
                    'skills/quant-brain-research/SKILL.md', 'skills/quant-brain-research/references/journeys.md'}
        assert required <= names, 'Source distribution is missing application or dependency files'
    else:
        raise ValueError('Expected a wheel or source tar.gz distribution')
    for name in names:
        parts = PurePosixPath(name).parts
        assert not PurePosixPath(name).is_absolute() and '..' not in parts, 'Unsafe archive path'
        assert not (set(parts) & FORBIDDEN), f'Non-runtime content in distribution: {name}'
        assert not any(part in {'.env', 'auth.json', 'credentials.json'} or
                       part.endswith(('.sqlite3', '.pem', '.key', '.log', '.pyc')) for part in parts), name


def distribution_metadata(path: Path):
    if path.suffix == '.whl':
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.endswith('.dist-info/METADATA')]
            assert len(names) == 1, 'Wheel needs exactly one metadata record'
            content = archive.read(names[0]).decode()
    else:
        with tarfile.open(path, 'r:gz') as archive:
            names = [member for member in archive.getmembers()
                     if len(PurePosixPath(member.name).parts) == 2 and member.name.endswith('/PKG-INFO')]
            assert len(names) == 1, 'Source archive needs exactly one root metadata record'
            content = archive.extractfile(names[0]).read().decode()
    return Parser().parsestr(content)


def verify_manifest(archives: list[Path], expected_revision: str | None = None) -> dict:
    """Bind both archives, their metadata and the checksum file to one revision."""
    paths = [path.resolve() for path in archives]
    assert len(paths) == 2 and len({path.parent for path in paths}) == 1, 'Expected one wheel and one source archive in one directory'
    assert sum(path.suffix == '.whl' for path in paths) == 1, 'Expected exactly one wheel'
    assert sum(path.name.endswith('.tar.gz') for path in paths) == 1, 'Expected exactly one source archive'
    directory = paths[0].parent
    manifest = json.loads((directory / 'build-info.json').read_text())
    assert re.fullmatch(r'[0-9a-f]{40,64}', manifest['revision']), 'Invalid manifest revision'
    if expected_revision is not None:
        assert manifest['revision'] == expected_revision, 'Manifest revision does not match the tested revision'
    records = manifest['artifacts']
    assert len(records) == 2 and {record['name'] for record in records} == {path.name for path in paths}, 'Manifest artifact list differs from tested archives'
    expected_sums = ''
    for record in sorted(records, key=lambda item: item['name']):
        assert re.fullmatch(r'[0-9a-f]{64}', record['sha256']), 'Invalid artifact digest'
        path = directory / record['name']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == record['sha256'], f'Artifact checksum mismatch: {path.name}'
        metadata = distribution_metadata(path)
        assert metadata['Name'] == manifest['project'], 'Artifact project differs from manifest'
        assert metadata['Version'] == manifest['version'], 'Artifact version differs from manifest'
        assert {part.strip() for part in metadata['Requires-Python'].split(',')} == {part.strip() for part in manifest['python'].split(',')}, 'Artifact Python requirement differs from manifest'
        expected_sums += f"{record['sha256']}  {record['name']}\n"
    assert (directory / 'SHA256SUMS').read_text() == expected_sums, 'SHA256SUMS differs from tested artifact records'
    assert {path.name for path in directory.iterdir()} == {path.name for path in paths} | {'build-info.json', 'SHA256SUMS'}, 'Unexpected files in delivery directory'
    return manifest


INSTALLED_CHECK = r'''
import asyncio, hashlib, json, os
from importlib import metadata
from importlib.resources import files
from pathlib import Path
import quant_brain
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from starlette.testclient import TestClient

source = Path(os.environ['QUANT_SOURCE_ROOT']).resolve()
package = Path(quant_brain.__file__).resolve()
assert not package.is_relative_to(source), 'Test is importing the checkout, not the installed package'
if os.environ.get('QUANT_INSTALL_TARGET'):
    assert package.is_relative_to(Path(os.environ['QUANT_INSTALL_TARGET']).resolve()), 'Source archive install was not imported'
installed = metadata.distribution('quant-brain-mcp')
assert package == Path(installed.locate_file('quant_brain/__init__.py')).resolve(), 'Package is an editable or unexpected source import'
assert installed.version == os.environ['QUANT_EXPECTED_VERSION'], 'Installed version differs from tested artifact'
for distribution in ('openai-codex', 'openai-codex-cli-bin', 'openai', 'anthropic',
                     'claude-agent-sdk', 'claude-code-sdk', 'litellm', 'google-genai', 'google-generativeai'):
    try:
        metadata.distribution(distribution)
    except metadata.PackageNotFoundError:
        pass
    else:
        raise AssertionError('Model SDK/CLI is installed: ' + distribution)
instructions = files('quant_brain.resources').joinpath('mcp-instructions.md').read_text()
assert 'model-independent' in instructions
catalog = json.loads(files('quant_brain.resources').joinpath('tool-catalog.json').read_text())
expected = catalog['tools']
assert len(expected) == len(set(expected)), 'Packaged catalogue contains duplicate tool names'
from quant_brain.cli.search_setup import setup
setup(Path('private-search-config'))
assert '127.0.0.1:8888:8080' in Path('private-search-config/compose.yml').read_text()
assert Path('private-search-config/.env').stat().st_size > 32

def payload(result):
    if isinstance(result, dict):
        assert not result.get('isError'), result
        return result.get('structuredContent') or json.loads(result['content'][0]['text'])
    assert not result.isError, result
    return result.structuredContent or json.loads(result.content[0].text)

def record(fid, value):
    return {'fact': dict(id=fid, entity_id='DEMO:RELEASE', metric='revenue', value=value,
        scale='million', kind='monetary', currency='INR', raw_value=value, raw_unit='INR million',
        period_start='2024-01-01', period_end='2024-12-31', basis='consolidated',
        available_at='2025-05-01T00:00:00Z', source_id='synthetic-release',
        source_locator='Synthetic release verification, revenue row'),
        'snapshot': dict(id='synthetic-release', provider='synthetic_example',
            published_at='2025-05-01T00:00:00Z', retrieved_at='2025-05-02T00:00:00Z')}

async def stdio(owner, mode):
    import sys
    params = StdioServerParameters(command=sys.executable, args=['-m', 'quant_brain.mcp.stdio'],
        cwd=os.getcwd(), env={**os.environ, 'QUANT_STDIO_OWNER': owner,
                             'QUANT_READ_ONLY': '1' if mode == 'readonly' else '0'})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            assert instructions.strip() in initialized.instructions
            tools = await session.list_tools()
            assert sorted(tool.name for tool in tools.tools) == sorted(expected), 'Installed stdio catalogue differs from packaged contract'
            async def call(name, arguments):
                return payload(await session.call_tool(name, arguments))
            if mode == 'write':
                local = await call('register_listings', {'listings': [{'exchange': 'NSE', 'symbol': 'LOCAL', 'entity_id': 'IN:LOCAL', 'security_type': 'EQUITY'}]})
                assert local['verification_status'] == 'unverified' and local['network_used'] is False
                resolved = await call('nse_resolve_company', {'query': 'LOCAL'})
                assert resolved['result']['network_used'] is False
                assert (await call('nse_get_quote', {'listing_id': 'NSE:LOCAL'}))['code'] == 'provider_disabled'
                status = await call('get_system_status', {})
                assert status['model_provider_required'] is False
                assert (await call('record_fact', record('stdio-a', '100')))['recorded']
                assert (await call('record_fact', record('stdio-b', '25')))['recorded']
                assert (await call('get_fact', {'fact_id': 'stdio-a'}))['normalized_value'] == '100000000'
                result = await call('calculate_metric', {'operation': 'ratio', 'fact_ids': ['stdio-a', 'stdio-b'], 'as_of': '2025-06-01T00:00:00Z'})
                assert result['value'] == '4', result
                inspected = await call('inspect_calculation', {'calculation_id': result['id']})
                assert inspected['calculation']['value'] == '4' and len(inspected['evidence']) == 2
                run = await call('create_research_run', {'question': 'Synthetic installed workspace check'})
                await call('attach_research_evidence', {'run_id': run['run_id'], 'fact_ids': ['stdio-a'], 'calculation_ids': [result['id']]})
                assert len((await call('inspect_research_run', {'run_id': run['run_id']}))['calculations']) == 1
            elif mode == 'foreign':
                foreign = await call('get_fact', {'fact_id': 'stdio-a'})
                missing = await call('get_fact', {'fact_id': 'unknown'})
                assert foreign['code'] == missing['code'] == 'insufficient_evidence'
                assert foreign['error'] == missing['error']
                refused = await call('calculate_metric', {'operation': 'ratio', 'fact_ids': ['stdio-a', 'stdio-b']})
                assert refused['code'] == 'insufficient_evidence'
                assert (await call('record_fact', record('stdio-a', '7')))['recorded']
                assert (await call('get_fact', {'fact_id': 'stdio-a'}))['normalized_value'] == '7000000'
            else:
                assert (await call('register_listings', {'listings': [{'exchange':'NSE','symbol':'BLOCKED','entity_id':'IN:BLOCKED','security_type':'EQUITY'}]}))['code'] == 'read_only_mode'
                assert (await call('get_fact', {'fact_id': 'stdio-a'}))['normalized_value'] == '100000000'
                assert (await call('record_fact', record('readonly-blocked', '1')))['code'] == 'read_only_mode'
                assert (await call('get_fact', {'fact_id': 'readonly-blocked'}))['code'] == 'insufficient_evidence'

async def check_stdio():
    await stdio('release-alice', 'write')
    await stdio('release-bob', 'foreign')
    await stdio('release-alice', 'readonly')
asyncio.run(check_stdio())

from quant_brain.mcp.http import create_app
with TestClient(create_app(), base_url='http://127.0.0.1') as client:
    assert client.get('/health').status_code == 200
    assert client.post('/mcp', json={}).status_code == 503

tokens = {'http-alice': 'a' * 40, 'http-bob': 'b' * 40}
os.environ['MCP_API_KEYS'] = json.dumps({owner: hashlib.sha256(token.encode()).hexdigest()
                                      for owner, token in tokens.items()})
# FastMCP caches its session manager; a new HTTP lifespan needs its own manager.
from quant_brain.mcp.server import mcp
mcp._session_manager = None
with TestClient(create_app(), base_url='http://127.0.0.1') as client:
    counter = 0
    def rpc(method, params, owner='http-alice'):
        global counter
        counter += 1
        response = client.post('/mcp', headers={'Authorization': 'Bearer ' + tokens[owner],
            'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-03-26'},
            json={'jsonrpc': '2.0', 'id': counter, 'method': method, 'params': params})
        assert response.status_code == 200, response.text
        if response.headers.get('content-type', '').startswith('text/event-stream'):
            result = next(json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: '))
        else:
            result = response.json()
        assert 'error' not in result, result
        return result['result']
    def call(name, arguments, owner='http-alice'):
        return payload(rpc('tools/call', {'name': name, 'arguments': arguments}, owner))
    assert client.post('/mcp', json={}).status_code == 401
    assert client.post('/mcp', headers={'Authorization': 'Bearer ' + 'x' * 40}, json={}).status_code == 401
    initialized = rpc('initialize', {'protocolVersion': '2025-03-26', 'capabilities': {},
                                    'clientInfo': {'name': 'distribution-check', 'version': '1'}})
    assert instructions.strip() in initialized['instructions']
    assert sorted(item['name'] for item in rpc('tools/list', {})['tools']) == sorted(expected)
    assert call('record_fact', record('http-a', '100'))['recorded']
    assert call('record_fact', record('http-b', '25'))['recorded']
    assert call('get_fact', {'fact_id': 'http-a'})['normalized_value'] == '100000000'
    assert call('calculate_metric', {'operation': 'ratio', 'fact_ids': ['http-a', 'http-b'],
                                    'as_of': '2025-06-01T00:00:00Z'})['value'] == '4'
    foreign = call('get_fact', {'fact_id': 'http-a'}, 'http-bob')
    missing = call('get_fact', {'fact_id': 'unknown'}, 'http-bob')
    assert foreign['code'] == missing['code'] == 'insufficient_evidence'
    assert foreign['error'] == missing['error']
    assert call('calculate_metric', {'operation': 'ratio', 'fact_ids': ['http-a', 'http-b']}, 'http-bob')['code'] == 'insufficient_evidence'
    assert call('record_fact', record('http-a', '7'), 'http-bob')['recorded']
    assert call('get_fact', {'fact_id': 'http-a'}, 'http-bob')['normalized_value'] == '7000000'
    assert call('get_fact', {'fact_id': 'http-a'})['normalized_value'] == '100000000'
    run = call('create_research_run', {'question': 'Synthetic HTTP workspace check'})
    assert call('inspect_research_run', {'run_id': run['run_id']}, 'http-bob')['error']['code'] == 'insufficient_evidence'
    assert call('inspect_research_run', {'run_id': run['run_id']})['run_id'] == run['run_id']
    os.environ['QUANT_READ_ONLY'] = '1'
    assert call('create_research_run', {'question': 'blocked'})['code'] == 'read_only_mode'
    assert call('inspect_research_run', {'run_id': run['run_id']})['run_id'] == run['run_id']
    assert call('record_fact', record('http-blocked', '1'))['code'] == 'read_only_mode'
    assert call('get_fact', {'fact_id': 'http-blocked'})['code'] == 'insufficient_evidence'
    assert call('get_fact', {'fact_id': 'http-a'})['normalized_value'] == '100000000'
print(f'Installed package passed: model-free dependencies, resources, exact {len(expected)}-tool catalogue, stdio/HTTP deterministic calls, ownership and read-only enforcement.')
'''


def verify_installed(version: str, *, target: Path | None = None) -> None:
    with TemporaryDirectory(prefix='quant-brain-distribution-') as directory:
        env = {**os.environ, 'QUANT_SOURCE_ROOT': str(Path(__file__).resolve().parents[2]),
               'QUANT_EXPECTED_VERSION': version,
               'QUANT_RESEARCH_DB': str(Path(directory) / 'research.sqlite3'),
               'QUANT_RESEARCH_ENABLED': '0', 'QUANT_THESIS_ENABLED': '1',
               'QUANT_STDIO_OWNER': 'distribution-check', 'QUANT_READ_ONLY': '0', 'MCP_API_KEYS': '',
               'DATABASE_URL': '', 'QUANT_TELEMETRY_ENABLED': '0',
               'QUANT_YFINANCE_ENABLED': '0', 'QUANT_EXCHANGE_FETCH_ENABLED': '0',
               'PYTHONPATH': str(target) if target else '', 'PYTHONNOUSERSITE': '1',
               'QUANT_INSTALL_TARGET': str(target) if target else ''}
        subprocess.run([sys.executable, '-c', INSTALLED_CHECK], cwd=directory, env=env,
                       check=True, timeout=180)


def verify_source_install(path: Path, version: str) -> None:
    """Build the final sdist offline, install without dependencies and verify that install."""
    with TemporaryDirectory(prefix='quant-brain-source-') as directory:
        root = Path(directory)
        wheels, target = root / 'wheels', root / 'installed'
        env = {**os.environ, 'PYTHONPATH': '', 'PYTHONNOUSERSITE': '1'}
        subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--no-build-isolation',
                        '--no-index', '--wheel-dir', str(wheels), str(path.resolve())],
                       cwd=root, env=env, check=True, timeout=180)
        built = list(wheels.glob('*.whl'))
        assert len(built) == 1, 'Source archive must produce exactly one wheel'
        verify_archive(built[0])
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--no-index',
                        '--target', str(target), str(built[0])], cwd=root, env=env, check=True, timeout=120)
        verify_installed(version, target=target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', nargs='+', type=Path)
    parser.add_argument('--installed', action='store_true', help='Verify the installed wheel outside the source checkout')
    parser.add_argument('--source-install', action='store_true', help='Build and verify an isolated install of the source archive offline')
    parser.add_argument('--expected-revision', help='Require the exact tested source revision in the manifest')
    args = parser.parse_args()
    try:
        for path in args.archives:
            verify_archive(path)
        manifest = verify_manifest(args.archives, args.expected_revision)
        if args.installed:
            verify_installed(manifest['version'])
        if args.source_install:
            source = next(path for path in args.archives if path.name.endswith('.tar.gz'))
            verify_source_install(source, manifest['version'])
        # Installation and tests must not silently change the files selected for delivery.
        verify_manifest(args.archives, args.expected_revision)
    except subprocess.CalledProcessError as exc:
        parser.exit(1, f'Distribution verification failed: subprocess exited with status {exc.returncode}\n')
    except (AssertionError, KeyError, OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Distribution verification failed: {exc}\n')
    print(f'Verified {len(args.archives)} distribution archives and revision/checksum manifest.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
