"""Release gates must reject broken documentation and accidental private artifacts."""
from pathlib import Path
import zipfile

import pytest

from scripts.dev.check_repository import check
from scripts.dev.verify_distribution import verify_archive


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
                'quant_brain/cli/filing_worker.py', 'quant_brain/resources/mcp-instructions.md')
    with zipfile.ZipFile(output, 'w') as archive:
        for name in (*required, *extra):
            archive.writestr(name, 'synthetic archive fixture')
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
