"""Release gates must reject broken documentation and accidental private artifacts."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile

import pytest

from scripts.dev.check_repository import check
from scripts.dev.verify_distribution import verify_archive, verify_manifest


@pytest.fixture
def repository(tmp_path):
    (tmp_path / 'README.md').write_text('# Example\n')
    (tmp_path / 'AGENTS.md').write_text('# Development\n')
    for name in ('docs', 'requirements', 'src', 'scripts', 'tests'):
        (tmp_path / name).mkdir()
    return tmp_path


def test_documentation_gate_accepts_external_urls_and_existing_local_links(repository):
    (repository / 'docs/guide.md').write_text('# Guide\n')
    (repository / 'README.md').write_text('[Guide](docs/guide.md#details) [External](https://example.com/no-local-file)')
    assert check(repository) == []


def test_documentation_gate_reports_missing_local_target(repository):
    (repository / 'README.md').write_text('[Missing](docs/missing.md)')
    assert check(repository) == ['README.md: missing local link docs/missing.md']


def test_dependency_include_is_resolved_relative_to_its_profile(repository):
    (repository / 'requirements/dev.txt').write_text('-r build.txt\n')
    assert check(repository) == ['requirements/dev.txt: missing dependency profile build.txt']
    (repository / 'requirements/build.txt').write_text('example==1.0\n')
    assert check(repository) == []


def test_python_syntax_errors_fail_repository_gate(repository):
    (repository / 'src/broken.py').write_text('def unfinished(\n')
    assert any('src/broken.py:1:' in message for message in check(repository))


def wheel(tmp_path, extra=()):
    output = tmp_path / 'example-1.0-py3-none-any.whl'
    required = ('quant_brain/mcp/http.py', 'quant_brain/mcp/stdio.py',
                'quant_brain/cli/filing_worker.py', 'quant_brain/resources/mcp-instructions.md',
                'quant_brain/resources/tool-catalog.json', 'quant_brain/core/web_research.py',
                'quant_brain/ui/research_inspector.py', 'quant_brain/cli/search_setup.py',
                'quant_brain/resources/search-compose.yml', 'quant_brain/resources/search-settings.yml')
    with zipfile.ZipFile(output, 'w') as archive:
        for name in (*required, *extra):
            archive.writestr(name, 'synthetic archive fixture')
        archive.writestr('example-1.0.dist-info/METADATA',
                         'Name: example\nVersion: 1.0\nRequires-Python: >=3.12,<3.13\n')
    return output


def test_runtime_archive_accepts_only_application_resources(tmp_path):
    verify_archive(wheel(tmp_path))


@pytest.mark.parametrize('accidental_file', ['.agents/skills/frontend-design/SKILL.md',
    'docs/architecture.md', 'quant_brain/private.sqlite3', 'quant_brain/credentials.json',
    '../outside.py'])
def test_runtime_archive_rejects_nonruntime_and_private_files(tmp_path, accidental_file):
    with pytest.raises(AssertionError):
        verify_archive(wheel(tmp_path, [accidental_file]))


def test_runtime_archive_rejects_missing_instructions(tmp_path):
    path = tmp_path / 'incomplete.whl'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('quant_brain/mcp/http.py', '# synthetic')
    with pytest.raises(AssertionError, match='missing application modules or resources'):
        verify_archive(path)


def source_archive(tmp_path, extra=()):
    output = tmp_path / 'example-1.0.tar.gz'
    required = ('pyproject.toml', 'LICENSE', 'src/quant_brain/mcp/http.py',
                'src/quant_brain/resources/mcp-instructions.md',
                'src/quant_brain/resources/tool-catalog.json', 'requirements/base.lock',
                'requirements/desk.lock', 'requirements/pdf.lock', 'requirements/build.txt',
                'src/quant_brain/resources/search-compose.yml', 'src/quant_brain/resources/search-settings.yml',
                'skills/quant-brain-research/SKILL.md', 'skills/quant-brain-research/references/journeys.md')
    with tarfile.open(output, 'w:gz') as archive:
        for name in (*required, *extra, 'PKG-INFO'):
            content = (b'Name: example\nVersion: 1.0\nRequires-Python: >=3.12,<3.13\n'
                       if name == 'PKG-INFO' else b'synthetic source fixture')
            member = tarfile.TarInfo('example-1.0/' + name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return output


@pytest.fixture
def release(tmp_path):
    archives = [wheel(tmp_path), source_archive(tmp_path)]
    records = [{'name': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
               for path in sorted(archives)]
    manifest = {'project': 'example', 'version': '1.0', 'python': '>=3.12,<3.13',
                'revision': 'a' * 40, 'artifacts': records}
    (tmp_path / 'build-info.json').write_text(json.dumps(manifest))
    (tmp_path / 'SHA256SUMS').write_text(''.join(f"{row['sha256']}  {row['name']}\n" for row in records))
    return archives


def test_manifest_binds_both_artifacts_metadata_revision_and_checksums(release):
    for path in release:
        verify_archive(path)
    assert verify_manifest(release, 'a' * 40)['version'] == '1.0'


def test_manifest_rejects_an_archive_changed_after_verification(release):
    verify_manifest(release, 'a' * 40)
    with release[0].open('ab') as stream:
        stream.write(b'changed after installed-package verification')
    with pytest.raises(AssertionError, match='checksum mismatch'):
        verify_manifest(release, 'a' * 40)


def test_manifest_rejects_a_different_source_revision(release):
    with pytest.raises(AssertionError, match='tested revision'):
        verify_manifest(release, 'b' * 40)


def test_manifest_rejects_metadata_version_mismatch(release):
    path = release[0].parent / 'build-info.json'
    manifest = json.loads(path.read_text())
    manifest['version'] = '2.0'
    path.write_text(json.dumps(manifest))
    with pytest.raises(AssertionError, match='version differs'):
        verify_manifest(release)


def test_manifest_rejects_mismatched_checksum_file(release):
    (release[0].parent / 'SHA256SUMS').write_text('0' * 64 + '  unrelated.whl\n')
    with pytest.raises(AssertionError, match='SHA256SUMS differs'):
        verify_manifest(release)


def test_manifest_rejects_an_extra_unverified_delivery_file(release):
    (release[0].parent / 'unverified-wheel.whl').write_bytes(b'not tested')
    with pytest.raises(AssertionError, match='Unexpected files'):
        verify_manifest(release)


def test_manifest_rejects_duplicate_artifact_records(release):
    path = release[0].parent / 'build-info.json'
    manifest = json.loads(path.read_text())
    manifest['artifacts'] = [manifest['artifacts'][0]] * 2
    path.write_text(json.dumps(manifest))
    with pytest.raises(AssertionError, match='artifact list differs'):
        verify_manifest(release)


def test_source_archive_rejects_links_before_build(tmp_path):
    path = source_archive(tmp_path)
    with tarfile.open(path, 'r:gz') as archive:
        members = [(member, archive.extractfile(member).read()) for member in archive.getmembers()]
    with tarfile.open(path, 'w:gz') as archive:
        for member, content in members:
            archive.addfile(member, io.BytesIO(content))
        link = tarfile.TarInfo('example-1.0/src/escape')
        link.type = tarfile.SYMTYPE
        link.linkname = '/outside'
        archive.addfile(link)
    with pytest.raises(AssertionError, match='Unsafe source archive member'):
        verify_archive(path)


def test_wheel_requires_packaged_catalogue(tmp_path):
    path = wheel(tmp_path)
    with zipfile.ZipFile(path) as archive:
        members = [(name, archive.read(name)) for name in archive.namelist()
                   if name != 'quant_brain/resources/tool-catalog.json']
    with zipfile.ZipFile(path, 'w') as archive:
        for name, content in members:
            archive.writestr(name, content)
    with pytest.raises(AssertionError, match='missing application modules or resources'):
        verify_archive(path)


def test_release_build_rejects_uncommitted_source_before_building(tmp_path, monkeypatch):
    from scripts.dev import build_release
    monkeypatch.setattr(build_release.subprocess, 'check_output', lambda *a, **k: ' M src/quant_brain/example.py\n')
    with pytest.raises(ValueError, match='clean committed checkout'):
        build_release.build(tmp_path / 'dist')
