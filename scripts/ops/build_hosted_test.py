#!/usr/bin/env python3
"""Build a disposable HTTP MCP + isolated loopback search test; no paid services."""
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[2]
SEARCH_REVISION = 'ffa88e3ba3ade64185d5754c839cdf5a80708c4a'


def run(*args, cwd=ROOT):
    subprocess.run([str(a) for a in args], cwd=cwd, check=True)


def main():
    run(sys.executable, '-m', 'pip', 'install', '--require-hashes', '-r', 'requirements/research.txt')
    run(sys.executable, '-m', 'pip', 'install', '-r', 'requirements/build.txt')
    run(sys.executable, '-m', 'pip', 'install', '--no-deps', '--no-build-isolation', '.')
    state = ROOT / '.hosted-test'
    state.mkdir(exist_ok=True)
    source = state / 'searxng'
    if not source.exists():
        run('git', 'init', source)
    run('git', 'fetch', '--depth=1', 'https://github.com/searxng/searxng.git', SEARCH_REVISION, cwd=source)
    run('git', 'checkout', '--detach', SEARCH_REVISION, cwd=source)
    search_env = state / 'search-env'
    if not search_env.exists():
        venv.EnvBuilder(with_pip=True).create(search_env)
    python = search_env / 'bin/python'
    run(python, '-m', 'pip', 'install', '--require-hashes', '-r', ROOT / 'deploy/test/search.lock')
    run(python, '-m', 'pip', 'check')
    run(sys.executable, '-m', 'pip', 'check')
    print('Disposable test build ready: isolated search, ephemeral research storage, authentication required.')


if __name__ == '__main__':
    main()
