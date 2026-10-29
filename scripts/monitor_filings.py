#!/usr/bin/env python3
"""Poll due filing watches locally. No model calls or external notifications."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.filing_monitor import FilingMonitor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="Owner in the local database; requires operator filesystem access")
    parser.add_argument("--db", required=True)
    parser.add_argument("--interval", type=int, help="Keep polling every 60–3600 seconds; omit for one poll")
    args = parser.parse_args()
    if args.interval is not None and not 60 <= args.interval <= 3600:
        parser.error("--interval must be 60–3600 seconds")
    service = FilingMonitor(args.db)
    try:
        while True:
            result = service.poll_filing_watches(args.owner, datetime.now(timezone.utc).isoformat())
            print(json.dumps(result), flush=True)
            if args.interval is None:
                return 1 if any(r["status"] != "checked" for r in result["results"]) else 0
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("Filing worker failed; inspect configuration and stored watch state.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
