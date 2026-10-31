"""Compatibility command for the retired embedded research runtime."""
from __future__ import annotations

import argparse
import json

from quant_brain.core.research_runtime import RETIRED_CODE, RETIRED_MESSAGE


def _format_diagnostics(result: dict) -> str:
    return json.dumps(result, indent=2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("login", "check", "diagnose"))
    # Old invocations fail explicitly without interpreting profiles or spawning a
    # login process. Accept legacy options solely for command compatibility.
    parser.add_argument("--device-auth", action="store_true")
    parser.add_argument("--codex-home")
    parser.add_argument("--include-request", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = {"status": "retired", "code": RETIRED_CODE, "error": RETIRED_MESSAGE}
    print(json.dumps(result) if args.json else RETIRED_MESSAGE)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
