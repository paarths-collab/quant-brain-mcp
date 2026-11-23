#!/usr/bin/env python3
"""Canonical local MCP transport for any client supporting standard stdio.

The launching OS user controls this process and selects the local research owner.
Remote access still uses the separately authenticated HTTP entry point.
"""
import contextlib
import os
import re
import sys
import argparse
import shlex
import stat
from pathlib import Path


def _load_config(directory):
    allowed={'QUANT_BROKER_ACCOUNTS','QUANT_CLIENT_TOKEN','MCP_API_KEYS','QUANT_THESIS_ENABLED','QUANT_RESEARCH_DB',
             'HOST','PORT','QUANT_SEC_USER_AGENT','QUANT_STDIO_OWNER','QUANT_EXCHANGE_FETCH_ENABLED',
             'QUANT_YFINANCE_ENABLED','QUANT_PDF_ENABLED','QUANT_READ_ONLY','QUANT_ARCHIVE_MAX_MIB','QUANT_ARCHIVE_MAX_COUNT',
             'QUANT_BACKUP_MAX_MIB','QUANT_TELEMETRY_ENABLED'}
    for filename in ('research-desk.env','research-sec.env','research-brokers.env'):
        path=directory/filename
        if not path.exists():
            if filename=='research-desk.env': raise ValueError('Missing local research configuration')
            continue
        if path.is_symlink() or not path.is_file(): raise ValueError('Local configuration must be a regular file')
        if os.name=='posix' and path.stat().st_mode & 0o077:
            raise ValueError('Local configuration must be private (mode 0600)')
        if path.stat().st_size>65536: raise ValueError('Local configuration exceeds its limit')
        for line in path.read_text().splitlines():
            if not line.strip() or line.lstrip().startswith('#'): continue
            parts=shlex.split(line)
            if len(parts)!=2 or parts[0]!='export' or '=' not in parts[1]:
                raise ValueError('Unsupported local configuration format')
            key,value=parts[1].split('=',1)
            if key not in allowed: raise ValueError('Unsupported local configuration setting')
            os.environ.setdefault(key,value)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config-directory',type=Path,help='Optional private directory created by setup_research_desk.py')
    args=parser.parse_args(argv)
    if args.config_directory:
        try: _load_config(args.config_directory)
        except (ValueError,OSError):
            print('Unable to load local MCP configuration; inspect the private setup files.',file=sys.stderr)
            return 2
    owner = os.environ.get('QUANT_STDIO_OWNER', 'local-research')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', owner):
        print('Invalid local MCP owner configuration.', file=sys.stderr)
        return 2
    # Import-time diagnostics must never corrupt JSON-RPC on stdout.
    with contextlib.redirect_stdout(sys.stderr):
        from quant_brain.mcp.server import mcp
        from quant_brain.core.http_security import authenticated_owner
    context = authenticated_owner.set(owner)
    try:
        mcp.run(transport='stdio')
    finally:
        authenticated_owner.reset(context)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
