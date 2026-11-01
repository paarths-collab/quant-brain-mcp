"""Export a private local SearXNG configuration; never starts Docker or a public service."""
import argparse
from importlib.resources import files
from pathlib import Path
import secrets
import os


def setup(directory):
    directory = Path(directory).expanduser()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError('Choose an empty private directory; existing files are never overwritten')
    for resource, name in [('search-compose.yml', 'compose.yml'), ('search-settings.yml', 'settings.yml')]:
        data = files('quant_brain.resources').joinpath(resource).read_text()
        with (directory / name).open('x') as handle:
            handle.write(data)
        os.chmod(directory / name, 0o600)
    secret_path = directory / '.env'
    fd = os.open(secret_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as handle:
        handle.write('QUANT_SEARCH_SECRET=' + secrets.token_hex(32) + '\n')
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    args = parser.parse_args()
    try:
        setup(args.directory)
    except (ValueError, OSError):
        parser.exit(1, 'Unable to export search configuration; choose an empty writable local directory.\n')
    print('Private search configuration exported. Run docker compose up -d in that directory; localhost port 8888 only.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
