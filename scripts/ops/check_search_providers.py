"""Check which configured search providers actually find NSE results documents.

Runs every configured provider (or --providers) for one sample company and prints,
per provider: queries made, results returned, official NSE results documents found
and errors. With --verify it downloads the newest document each provider found
(requires QUANT_EXCHANGE_FETCH_ENABLED=1) and confirms the parser reads it for the
same company. Nothing is stored. API keys are never printed.

    python scripts/ops/check_search_providers.py
    python scripts/ops/check_search_providers.py --providers exa,searxng --verify
    python scripts/ops/check_search_providers.py --company "Tata Consultancy Services Limited" --symbol TCS
"""
from __future__ import annotations

import argparse
import sys

from quant_brain.core import results_discovery as rd


def verify(url: str, company: str, symbol: str) -> str:
    from quant_brain.core.filing_fetch import fetch_filing
    from quant_brain.core.filing_parser import parse_filing
    stamp = rd.filed_at(url)
    try:
        body = fetch_filing(url)
        parsed = parse_filing(body, market="IN", entity_id=f"IN:{symbol}", entity_name=company, source_url=url,
                              available_at=stamp.isoformat() if stamp else None, source_kind="official_https_download")
    except Exception as exc:  # report, never crash the check
        return f"refused: {str(exc)[:120]}"
    periods = sorted({f"{f.period_end} {f.basis}" for f in parsed.facts if f.metric == "revenue"})
    return f"ok: {len(parsed.facts)} facts ({parsed.parser}); revenue periods {', '.join(periods) or 'none'}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--company", default="Larsen & Toubro Limited", help="exact registered company name")
    parser.add_argument("--symbol", default="LT", help="NSE symbol")
    parser.add_argument("--providers", help=f"comma-separated subset of {','.join(rd.PROVIDERS)}")
    parser.add_argument("--verify", action="store_true", help="download and parse the newest document per provider")
    args = parser.parse_args(argv)
    requested = [p.strip() for p in args.providers.split(",")] if args.providers else None
    try:
        providers = rd.configured_providers(requested)
    except ValueError as exc:
        print(f"Configuration problem: {exc}", file=sys.stderr)
        return 2
    if not providers:
        print("No search provider is configured. Set at least one of: "
              + ", ".join(f"{rd._ENV[p]} ({p})" for p in rd.PROVIDERS)
              + ". Without one, Quant Brain uses the recorded NSE feed and asks your MCP client to search.")
        return 1
    found = rd.find_results_pages(args.company, args.symbol, limit=24, providers=providers, compare=True)
    print(f"Company: {args.company} ({args.symbol})")
    print(f"{'provider':<11} {'queries':>7} {'results':>7} {'NSE docs':>8}  errors")
    working = 0
    for row in found["providers"]:
        print(f"{row['provider']:<11} {row['queries']:>7} {row['results']:>7} {row['results_documents']:>8}  "
              + ("; ".join(row["errors"][:2]) or "-"))
        working += bool(row["results_documents"])
    print(f"\nDistinct official documents found: {len(found['candidates'])}")
    for item in found["candidates"][:8]:
        print(f"  {item['filed_at'][:10]}  {', '.join(item['found_by']):<20} {item['url']}")
    if args.verify:
        print("\nVerification (download + parse, nothing stored):")
        for provider in providers:
            mine = [c for c in found["candidates"] if provider in c["found_by"]]
            print(f"  {provider:<11} " + (verify(mine[0]["url"], args.company, args.symbol) if mine else "no document to verify"))
    print(f"\n{working} of {len(providers)} provider(s) found official NSE results documents.")
    return 0 if working else 1


if __name__ == "__main__":
    raise SystemExit(main())
