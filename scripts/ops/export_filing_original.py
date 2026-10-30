#!/usr/bin/env python3
"""Export an owner-scoped archived filing original to a new private file."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from quant_brain.core.filing_retrieval import RetrievalService


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--entity-id", required=True)
    parser.add_argument("--archive-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if not args.db.is_file():
            raise ValueError("database unavailable")
        body, _ = RetrievalService(args.db).read(args.owner, args.entity_id, args.archive_id)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(args.output, flags, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(body)
        print("Filing original exported.")
        return 0
    except Exception:  # Keep database and filesystem details out of CLI output.
        print("Unable to export filing original.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
