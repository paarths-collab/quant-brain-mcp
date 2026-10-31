"""Back up and migrate an existing research database after stopping old processes."""
import argparse
import json

from quant_brain.core.release_migration import migrate


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--backup", required=True, help="New private backup archive; never overwrites a file")
    args = parser.parse_args(argv)
    result = migrate(args.database, args.backup)
    print(json.dumps(result, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
