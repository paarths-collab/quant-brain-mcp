"""Build the public demo seed from official filings you downloaded yourself.

Usage:
    python scripts/demos/build_demo_seed.py --sources ../qb-demo-sources

Reads config/demo/companies.json, parses each listed document with the normal
filing parser and writes src/quant_brain/resources/demo_seed.json. Only the
extracted facts, source links and file hashes are written; the source files
themselves stay outside the repository. Nothing is downloaded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from quant_brain.core.filing_parser import PARSER_VERSION, parse_filing

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "config" / "demo" / "companies.json"
OUTPUT = ROOT / "src" / "quant_brain" / "resources" / "demo_seed.json"


def build(sources: Path, manifest: Path = MANIFEST) -> dict:
    spec = json.loads(manifest.read_text())
    companies = []
    for company in spec["companies"]:
        snapshots, facts, documents = {}, {}, []
        for doc in company["documents"]:
            path = sources / doc["file"]
            if not path.is_file():
                raise SystemExit(f"missing source file for {company['symbol']}: {path}")
            body = path.read_bytes()
            parsed = parse_filing(
                body, market="IN", entity_id=company["entity_id"], entity_name=company["name"],
                source_url=doc["source_url"], available_at=doc["available_at"],
                source_kind="official_https_download", currency_hint=doc.get("currency_hint"),
                retrieved_at=datetime.fromisoformat(doc["available_at"].replace("Z", "+00:00")),
            )
            snapshots[parsed.snapshot.id] = parsed.snapshot.model_dump(mode="json")
            for fact in parsed.facts:
                facts[fact.id] = fact.model_dump(mode="json")
            documents.append({
                "title": doc.get("title") or doc["file"],
                "source_url": doc["source_url"],
                "available_at": doc["available_at"],
                "sha256": hashlib.sha256(body).hexdigest(),
                "parser": parsed.parser,
                "facts": len(parsed.facts),
            })
        companies.append({
            "symbol": company["symbol"],
            "entity_id": company["entity_id"],
            "name": company["name"],
            "sector": company["sector"],
            "documents": documents,
            "events": company.get("events", []),
            "snapshots": sorted(snapshots.values(), key=lambda s: s["id"]),
            "facts": sorted(facts.values(), key=lambda f: f["id"]),
        })
    return {"parser_version": PARSER_VERSION, "companies": companies}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sources", required=True, type=Path, help="folder holding the downloaded filings")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    seed = build(args.sources)
    args.output.write_text(json.dumps(seed, indent=1, sort_keys=True) + "\n")
    for company in seed["companies"]:
        print(f"{company['symbol']}: {len(company['facts'])} facts from {len(company['documents'])} document(s)")
    print(f"wrote {args.output.relative_to(ROOT) if args.output.is_relative_to(ROOT) else args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
