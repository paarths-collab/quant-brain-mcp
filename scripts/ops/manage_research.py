#!/usr/bin/env python3
"""Explicit local maintenance, never invoked by MCP: remove an owned watch or thesis,
or list/quarantine stored facts that no longer pass validation."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "src"))
from quant_brain.core.fact_store import FactStore


def remove_record(path,owner,kind,record_id):
    path=Path(path)
    if not path.is_file() or path.is_symlink(): raise ValueError('Existing local database required')
    if kind not in ('watch','thesis') or not owner or not record_id: raise ValueError('Invalid removal request')
    with FactStore(path)._connection() as db:
        db.execute('BEGIN IMMEDIATE')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        table='desk_watches' if kind=='watch' else 'thesis_definitions'
        if table not in tables or not db.execute(f'SELECT 1 FROM {table} WHERE owner=? AND id=?',(owner,record_id)).fetchone():
            raise ValueError('Owned record not found')
        watches=[]
        if 'desk_watches' in tables:
            watches=db.execute('SELECT id,lease_until FROM desk_watches WHERE owner=? AND '+('id' if kind=='watch' else 'thesis_id')+'=?',(owner,record_id)).fetchall()
        now=datetime.now(timezone.utc)
        if any(r['lease_until'] and datetime.fromisoformat(r['lease_until'])>now for r in watches):
            raise ValueError('Stop the worker and let active leases expire before removal')
        removed={'watches':0,'theses':0,'checkpoints':0}
        for row in watches:
            removed['watches']+=db.execute('DELETE FROM desk_watches WHERE owner=? AND id=?',(owner,row['id'])).rowcount
        if kind=='thesis':
            if 'thesis_checkpoints' in tables:
                removed['checkpoints']=db.execute('DELETE FROM thesis_checkpoints WHERE owner=? AND thesis_id=?',(owner,record_id)).rowcount
            removed['theses']=db.execute('DELETE FROM thesis_definitions WHERE owner=? AND id=?',(owner,record_id)).rowcount
        return removed


def fact_maintenance(path,owner,kind):
    path=Path(path)
    if not path.is_file() or path.is_symlink(): raise ValueError('Existing local database required')
    store=FactStore(path)
    if kind=='check-facts': return {'invalid_facts':store.invalid_facts(owner)}
    return {'quarantined':store.quarantine_invalid_facts(owner)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',required=True)
    parser.add_argument('--owner',required=True)
    parser.add_argument('kind',choices=('watch','thesis','check-facts','quarantine-facts'))
    parser.add_argument('record_id',nargs='?')
    args=parser.parse_args()
    if args.kind in ('check-facts','quarantine-facts'):
        try: print(json.dumps(fact_maintenance(args.db,args.owner,args.kind)));return 0
        except (ValueError,OSError):
            print('Fact maintenance refused: an existing local database and owner are required.',file=sys.stderr);return 1
    try: print(json.dumps(remove_record(args.db,args.owner,args.kind,args.record_id)));return 0
    except (ValueError,OSError):
        print('Removal refused: check ownership, record ID and active worker leases.',file=sys.stderr);return 1
if __name__=='__main__':raise SystemExit(main())
