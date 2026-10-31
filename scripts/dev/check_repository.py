#!/usr/bin/env python3
"""Check local documentation links, dependency includes and Python syntax."""
from __future__ import annotations

import ast
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def check(root: Path) -> list[str]:
    errors = []
    documents = [root / 'README.md', root / 'AGENTS.md']
    for directory in ('docs', 'scripts', 'examples', 'deploy', 'requirements', 'legal'):
        documents.extend(p for p in (root / directory).rglob('*.md') if 'third-party' not in p.parts)
    for path in documents:
        if not path.exists():
            errors.append(f'Missing project guide: {path.relative_to(root)}')
            continue
        for link in re.findall(r'\]\(([^\s)]+)\)', path.read_text()):
            parts = urlsplit(link)
            if parts.scheme or parts.netloc or not parts.path:
                continue
            target = unquote(parts.path)
            if target.startswith('/') or not (path.parent / target).exists():
                errors.append(f'{path.relative_to(root)}: missing local link {target}')
    for path in sorted((root / 'requirements').glob('*')):
        if path.suffix not in {'.in', '.txt', '.lock'}:
            continue
        for include in re.findall(r'^\s*-r\s+([^\s#]+)', path.read_text(), re.M):
            if not (path.parent / include).is_file():
                errors.append(f'{path.relative_to(root)}: missing dependency profile {include}')
    for directory in ('src', 'scripts', 'tests'):
        for path in (root / directory).rglob('*.py'):
            try:
                ast.parse(path.read_text(encoding='utf-8'), filename=str(path.relative_to(root)))
            except SyntaxError as exc:
                errors.append(f'{path.relative_to(root)}:{exc.lineno}: {exc.msg}')
    return errors


def main() -> int:
    errors = check(ROOT)
    if errors:
        print('\n'.join(errors))
        return 1
    print('Repository checks passed: documentation links, dependency includes and Python syntax.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
