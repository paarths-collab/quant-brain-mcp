#!/usr/bin/env python3
"""Analyze local/official filings and supported financial questions and export a source-bound answer pack.

No model calls. Manifest local paths are accepted ONLY by this CLI, never MCP.
Exit 0: all comparisons computed; 2: completed with refusals; 1: invalid/unreadable input.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from quant_brain.core.filing_parser import MAX_BYTES
from quant_brain.core.filing_service import FilingService
from quant_brain.core.financial_facts import FactContractError
from scripts.ops.export_evidence_pack import _check_target, _run, ExportError


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest",required=True,type=Path,help="JSON document metadata and explicit comparison selectors")
    parser.add_argument("--db",required=True,type=Path,help="local SQLite output database")
    parser.add_argument("--out-dir",required=True,type=Path,help="directory for evidence.json and evidence.md")
    parser.add_argument("--owner",default="local-filing-user")
    parser.add_argument("--earnings-review",action="store_true",help="Run the defined annual earnings checklist for one document")
    parser.add_argument("--company-type",choices=["non_financial","financial"],help="Explicit sector profile for earnings review")
    args=parser.parse_args(argv)
    try:
        if args.manifest.stat().st_size>256*1024: raise ValueError("manifest exceeds 256 KiB; use paths for document bytes")
        spec=json.loads(args.manifest.read_text())
        if not isinstance(spec,dict) or set(spec)-{"documents","comparisons","as_of","question"}:
            raise ValueError("manifest accepts documents, comparisons, as_of and question only")
        if not isinstance(spec.get("documents"),list) or not 1<=len(spec["documents"])<=3:
            raise ValueError("manifest needs 1 to 3 documents")
        for doc in spec["documents"]:
            if not isinstance(doc,dict): raise ValueError("each document must be an object")
            if "path" in doc:
                if "url" in doc or "content_base64" in doc: raise ValueError("choose path or url, not both")
                path=args.manifest.parent/Path(doc.pop("path"))
                with path.open("rb") as handle: body=handle.read(MAX_BYTES+1)
                if len(body)>MAX_BYTES: raise ValueError("document exceeds 40 MiB")
                doc["content_base64"]=base64.b64encode(body).decode("ascii")
        args.out_dir.mkdir(parents=True,exist_ok=True)
        for filename in ("evidence.json","evidence.md"):
            _check_target(args.out_dir/filename,"output",False)
        if args.earnings_review:
            if len(spec["documents"])!=1 or spec.get("comparisons") or spec.get("question"):
                raise ValueError("Earnings review needs one document; omit question and comparisons to use the defined checklist")
            if args.company_type is None: raise ValueError("Earnings review requires --company-type")
            result=FilingService(args.db).review_earnings(args.owner,spec["documents"][0],args.company_type,as_of=spec.get("as_of"))
        else:
            if args.company_type is not None: raise ValueError("--company-type requires --earnings-review")
            result=FilingService(args.db).analyze(args.owner,**spec)
        _run(argparse.Namespace(db=args.db,owner=args.owner,job_id=result["job_id"],
            out=args.out_dir/"evidence.json",markdown=args.out_dir/"evidence.md",force=False))
        print(json.dumps({"job_id":result["job_id"],"answers":result["answers"]},indent=2))
        return 0 if all(a["status"]=="computed" for a in result["answers"]) else 2
    except (ValueError,OSError,FactContractError,ExportError) as exc:
        print(f"filing analysis failed: {str(exc)[:500]}",file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
