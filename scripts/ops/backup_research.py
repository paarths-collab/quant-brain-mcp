#!/usr/bin/env python3
"""Create, verify or restore private local research backups."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from quant_brain.core.research_backup import create_backup, verify_backup, restore_backup, BackupLimitError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='operation', required=True)
    create = sub.add_parser('create')
    create.add_argument('source')
    create.add_argument('archive')
    verify = sub.add_parser('verify')
    verify.add_argument('archive')
    restore = sub.add_parser('restore')
    restore.add_argument('archive')
    restore.add_argument('destination')
    args = parser.parse_args()
    try:
        result = (create_backup(args.source, args.archive) if args.operation == 'create' else
                  verify_backup(args.archive) if args.operation == 'verify' else
                  restore_backup(args.archive, args.destination))
        print(json.dumps(result))
        return 0
    except BackupLimitError:
        print('backup_size_limit: adjust QUANT_BACKUP_MAX_MIB (16-4096) for available disk and retry; no existing database was replaced.', file=sys.stderr)
        return 1
    except Exception:
        print('Backup operation failed; check database, archive and destination.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
