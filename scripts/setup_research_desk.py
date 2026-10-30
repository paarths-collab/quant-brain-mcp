#!/usr/bin/env python3
"""Create a private local configuration shared by the research dashboard and MCP."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import re


def _write_private(target, config):
    with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        stream.write("".join(f"export {key}={shlex.quote(value)}\n" for key, value in config.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path(".quant-brain"))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--configure-sec", action="store_true",
                        help="Optionally prompt for this self-hosted installation's SEC contact; saved separately from credentials")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be from 1024 to 65535")
    folder = args.directory.resolve()
    sec_target = folder / "research-sec.env"
    sec_agent = None
    if args.configure_sec and not sec_target.exists():
        try:
            contact = input("SEC contact email (sent with SEC requests; leave blank to skip): ").strip()
        except EOFError:
            parser.error("SEC setup needs contact input; omit --configure-sec to use offline or non-SEC tools")
        if contact:
            sec_agent = f"QuantBrainResearch/1.0 {contact}"
            if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}", contact) or len(sec_agent) > 250:
                parser.error("Enter one valid contact email without a name, spaces or newlines")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / "research-desk.env"
    token = secrets.token_urlsafe(32)
    config = {"QUANT_CLIENT_TOKEN": token,
              "MCP_API_KEYS": json.dumps({"local-research": hashlib.sha256(token.encode()).hexdigest()}),
              "QUANT_THESIS_ENABLED": "1", "QUANT_RESEARCH_DB": str(folder / "research.sqlite3"),
              "HOST": "127.0.0.1", "PORT": str(args.port)}
    try:
        _write_private(target, config)
    except FileExistsError:
        print("Configuration already exists; reuse it. No credentials were replaced.")
    else:
        print("Created private research-desk.env. Source it in both dashboard and MCP terminals.")
    if sec_agent:
        try:
            _write_private(sec_target, {"QUANT_SEC_USER_AGENT": sec_agent})
        except FileExistsError:
            print("SEC configuration already exists; no contact was replaced.")
        else:
            print("Created private research-sec.env. Source it in dashboard, MCP and worker terminals before restarting them.")
    elif args.configure_sec:
        print("SEC configuration already exists; reuse it." if sec_target.exists() else "SEC setup skipped. Offline and non-SEC tools remain available.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
