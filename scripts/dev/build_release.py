#!/usr/bin/env python3
"""Build versioned distributions and checksums for private artifact delivery."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def in_directory(path: Path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def build(output: Path, expected_revision: str | None = None) -> dict:
    from setuptools.build_meta import build_sdist, build_wheel

    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError('Build output must be empty to avoid mixing revisions.')
    if subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=normal'], cwd=ROOT, text=True).strip():
        raise ValueError('Release builds require a clean committed checkout so the manifest identifies the tested source.')
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if not re.fullmatch(r'[0-9a-f]{40,64}', revision):
        raise ValueError('Git returned an invalid source revision.')
    if expected_revision is not None and revision != expected_revision:
        raise ValueError('Checkout does not match the requested source revision.')
    metadata = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    with in_directory(ROOT):
        names = [build_wheel(str(output)), build_sdist(str(output))]
    records = [{'name': name, 'sha256': hashlib.sha256((output / name).read_bytes()).hexdigest()}
               for name in sorted(names)]
    manifest = {'project': metadata['name'], 'version': metadata['version'],
                'python': metadata['requires-python'], 'revision': revision, 'artifacts': records}
    (output / 'build-info.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    (output / 'SHA256SUMS').write_text(''.join(f"{r['sha256']}  {r['name']}\n" for r in records))
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist')
    parser.add_argument('--expected-revision', help='Require the checkout to match the tested CI revision')
    args = parser.parse_args()
    try:
        result = build(args.output, args.expected_revision)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f'Build failed: {type(exc).__name__}: {exc}\n')
    print(f"Built {len(result['artifacts'])} distributions for {result['revision']}.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
