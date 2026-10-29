#!/usr/bin/env python3
"""Create a private local configuration shared by the research dashboard and MCP."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path(".quant-brain"))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be from 1024 to 65535")
    folder = args.directory.resolve()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / "research-desk.env"
    token = secrets.token_urlsafe(32)
    config = {"QUANT_CLIENT_TOKEN": token,
              "MCP_API_KEYS": json.dumps({"local-research": hashlib.sha256(token.encode()).hexdigest()}),
              "QUANT_THESIS_ENABLED": "1", "QUANT_RESEARCH_DB": str(folder / "research.sqlite3"),
              "HOST": "127.0.0.1", "PORT": str(args.port)}
    try:
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write("".join(f"export {key}={shlex.quote(value)}\n" for key, value in config.items()))
    except FileExistsError:
        print("Configuration already exists; reuse it. No credentials were replaced.")
        return 0
    print("Created private research-desk.env. Source it in both dashboard and MCP terminals.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
