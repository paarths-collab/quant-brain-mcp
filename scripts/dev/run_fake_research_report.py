#!/usr/bin/env python3
"""Run ONE complete research job with a fake model and synthetic market data, then write a dated report.

Everything runs through the real ResearchService, store, workflow, LangGraph graph and RSI code;
the model, Yahoo and official-site retrieval are fakes (tests/research_fakes.py): every data-fetch function the
quant path calls is monkeypatched, and a Python-socket guard catches stray attempts. The output is a SIMULATION used to exercise and inspect the pipeline; it is not research.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant_brain.core.instrument_resolver import StaticInstrumentResolver  # noqa: E402
from quant_brain.core.research_evaluation import evaluate_report  # noqa: E402
from quant_brain.core.research_service import ResearchService  # noqa: E402
from quant_brain.core.research_store import ResearchStore  # noqa: E402
from quant_brain.core.research_workflow import ResearchReport  # noqa: E402
from tests.research_fakes import FakeMarketData, RuntimeFactory, offline_environment, warm_up, wilder_rsi  # noqa: E402

LABEL = "SIMULATION — fake model and synthetic market data; not research"
OWNER = "fake-report-script"
DEFAULT_QUESTION = "What does a 14-day RSI and the latest results say about this company?"


def git_commit() -> str:
    try:
        done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_ROOT, capture_output=True,
                              text=True, timeout=5, check=True)
        return done.stdout.strip() or "unavailable"
    except Exception:
        return "unavailable"


def run_fake_report(question: str, tickers: list[str], depth: str, workdir: Path) -> dict:
    """Run one job end to end offline; return everything needed to render the report."""
    warm_up()  # keep first-use imports out of the reported latency
    symbols = [t.strip().upper().removesuffix(".NS") for t in tickers]
    factory = RuntimeFactory(include_failed_source=True)
    with offline_environment() as env:
        factory.market = env.market
        service = ResearchService(ResearchStore(workdir / "research.sqlite3"), factory, timeout=120,
                                  instrument_resolver=StaticInstrumentResolver(symbols))
        started = time.monotonic()
        try:
            job = service.start(OWNER, question, tickers, depth)
            deadline = time.monotonic() + 120
            status = service.status(OWNER, job["id"])
            while status["status"] not in {"completed", "failed", "cancelled"} and time.monotonic() < deadline:
                time.sleep(0.02)
                status = service.status(OWNER, job["id"])
            result = service.report(OWNER, job["id"])
        finally:
            service.close()
        latency_ms = (time.monotonic() - started) * 1000
        data = {
            "job": status, "result": result, "latency_ms": latency_ms, "tickers": job["tickers"],
            "calls": list(factory.runtimes[0].calls) if factory.runtimes else [],
            "provider_calls": list(env.market.calls), "source_calls": list(env.sources.calls),
            "network_attempts": list(env.network.attempts), "market": env.market,
        }
    if result.get("report"):
        data["report"] = ResearchReport.model_validate(result["report"])
        data["scorecard"] = evaluate_report(data["report"], latency_ms=latency_ms, estimated_cost_usd=0.0)
        data["recomputed"] = recompute_rsi(data["report"], env.market)
    return data


def recompute_rsi(report: ResearchReport, market: FakeMarketData) -> list[dict]:
    """Independent plain-numpy Wilder RSI over the same synthetic closes, per calculation claim."""
    evidence = {e.id: e for e in report.evidence}
    rows = []
    for claim in report.claims:
        if claim.kind != "calculation":
            continue
        excerpt = " ".join(evidence[eid].excerpt for eid in claim.evidence_ids)
        ticker = next((t for t in report.tickers if t in claim.text), None)
        cited = re.search(r"RSI\(14\)=([0-9.]+)", excerpt)
        window = re.search(r"window (\S+) to (\S+), (\d+) daily rows", excerpt)
        if ticker is None or not cited:
            rows.append({"claim": claim.id, "ticker": ticker, "cited": None, "recomputed": None})
            continue
        closes = market.frame(ticker, "1y")["Close"]
        value = wilder_rsi(closes.to_numpy())
        rows.append({"claim": claim.id, "ticker": ticker, "cited": float(cited.group(1)), "recomputed": round(value, 4),
                     "window": [window.group(1), window.group(2), int(window.group(3))] if window else None,
                     "seed": market.seed})
    return rows


def _cell(value) -> str:
    return str(value if value is not None else "—").replace("|", "\\|").replace("\n", " ")


def _table(header: list[str], body: list[list]) -> list[str]:
    if not body:
        return ["_none_", ""]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in body]
    return lines + [""]


def coverage_rows(report: ResearchReport, scorecard: dict) -> list[list]:
    """Numerator/denominator behind each scorecard ratio, recomputed from the report and cross-checked."""
    evidence = {e.id: e for e in report.evidence}
    cited = {eid for c in report.claims for eid in c.evidence_ids}
    web = [evidence[eid] for eid in sorted(cited) if str(evidence[eid].url).startswith(("http://", "https://"))]
    status = lambda item: report.source_retrievals.get(item.id, {}).get("status")  # noqa: E731
    calc = [c for c in report.claims if c.kind == "calculation"]
    verified = set(report.verified_claim_ids)
    tools = [e for call in report.execution_trace for e in call.get("tool_events", []) if e.get("type") == "mcpToolCall"]
    retrieved = sum(status(i) == "retrieved" for i in web)
    failed = sum(status(i) == "failed" for i in web)
    ok_tools = sum(e.get("status") == "completed" and not e.get("has_error") for e in tools)
    metrics = [
        ("citation_coverage", sum(bool(c.evidence_ids) for c in report.claims), len(report.claims)),
        ("verified_claim_coverage", sum(c.id in verified for c in report.claims), len(report.claims)),
        ("calculation_method_coverage", sum(bool(c.method) for c in calc), len(calc)),
        ("publication_date_coverage", sum(i.published_at is not None for i in web), len(web)),
        ("retrieved_source_coverage", retrieved, len(web)),
        ("attempted_source_success_rate", retrieved, retrieved + failed),
        ("tool_call_success_rate", ok_tools, len(tools)),
        ("failed_source_citation_rate", failed, len(web)),
    ]
    rows = []
    for name, numerator, denominator in metrics:
        expected = round(numerator / denominator, 4) if denominator else None
        reported = scorecard["automatic"][name]
        note = "" if expected == reported else f" (MISMATCH: recomputed {expected})"
        rows.append([name, f"{numerator}/{denominator}", "n/a (no denominator)" if reported is None else f"{reported}{note}"])
    return rows


def render_markdown(data: dict, run_date: str, commit: str) -> str:
    out = [f"# {LABEL}", "",
           f"- Run date (UTC): {run_date}", f"- Git commit: {commit}",
           "- Generated by `scripts/dev/run_fake_research_report.py` through the real service, store, workflow and RSI code.",
           "- The model is scripted, market data is seeded synthetic OHLC, and source retrieval is simulated. "
           "None of the numbers, sources or conclusions below describe a real company.",
           f"- Python-socket network attempts caught by the guard: {len(data['network_attempts'])}; synthetic provider calls: "
           f"{len(data['provider_calls'])}; simulated source fetches: {len(data['source_calls'])}",
           f"- Job: `{data['job']['id']}` status `{data['job']['status']}` stage `{data['job']['stage']}`", ""]
    report: ResearchReport | None = data.get("report")
    if report is None:
        out += ["## Result", "", f"The job did not complete: status `{data['job']['status']}`, error: {data['job']['error']}", ""]
        return "\n".join(out)
    scorecard, market = data["scorecard"], data["market"]
    out += ["## Question & tickers", "", f"- Question: {report.question}", f"- Tickers: {', '.join(report.tickers)}",
            f"- Depth: {report.depth}; market {report.market}, currency {report.currency}, timezone {report.market_timezone}", ""]

    out += ["## Sources", ""]
    rows = []
    for item in report.evidence:
        record = report.source_retrievals.get(item.id)
        if str(item.url).startswith("urn:"):
            retrieval = "n/a (tool evidence, not a document)"
        elif record is None:
            retrieval = "missing: no retrieval record (not fetched)"
        else:
            retrieval = record["status"] + (f": {record['reason']}" if record.get("reason") else "")
        rows.append([item.id, item.source_type, item.title, item.url, item.published_at.isoformat() if item.published_at else None,
                     item.retrieved_at.isoformat(), retrieval])
    out += _table(["id", "type", "title", "url", "published_at", "retrieved_at", "retrieval"], rows)

    out += ["## Calculations", ""]
    evidence = {e.id: e for e in report.evidence}
    recomputed = {r["claim"]: r for r in data.get("recomputed", [])}
    calculations = [c for c in report.claims if c.kind == "calculation"]
    for claim in calculations or []:
        sources = [evidence[eid] for eid in claim.evidence_ids]
        out += [f"### {claim.id}", f"- Claim: {claim.text}", f"- Method: {claim.method}",
                f"- Inputs / tool: {', '.join(str(s.url) for s in sources)}",
                f"- Computed value (from the tool evidence excerpt): {' '.join(s.excerpt for s in sources)}"]
        check = recomputed.get(claim.id)
        if check and check["recomputed"] is not None:
            rows = market.frame(check["ticker"], "1y")
            out += [f"- Synthetic data window: {rows.index[0].date()} to {rows.index[-1].date()}, {len(rows)} daily rows, seed {check['seed']}",
                    f"- Independent recomputation (plain-numpy Wilder RSI on the same synthetic closes): {check['recomputed']} "
                    f"vs cited {check['cited']}; difference {abs(check['recomputed'] - check['cited']):.4f}"]
        out.append("")
    if not calculations:
        out += ["_No calculation claim in this report._", ""]

    verified = set(report.verified_claim_ids)
    unverified = [c.id for c in report.claims if c.id not in verified]
    out += ["## Claims & verification", "", f"- Verification basis: `{report.verification_basis}` (a scripted reviewer role; not independent attestation)",
            f"- Verified claim ids: {', '.join(report.verified_claim_ids) or 'none'}",
            f"- Unverified claim ids: {', '.join(unverified) or 'none'}", ""]
    out += _table(["id", "kind", "verified", "evidence", "text"],
                  [[c.id, c.kind, "yes" if c.id in verified else "NO", ", ".join(c.evidence_ids), c.text] for c in report.claims])

    auto = scorecard["automatic"]
    cited = {eid for c in report.claims for eid in c.evidence_ids}
    no_text = sorted(e.id for e in report.evidence if e.id in cited and str(e.url).startswith(("http://", "https://"))
                     and report.source_retrievals.get(e.id, {}).get("status") != "retrieved")
    undated = sorted(e.id for e in report.evidence if e.id in cited and e.published_at is None and not str(e.url).startswith("urn:"))
    failed_sources = sorted(i for i, r in report.source_retrievals.items() if r.get("status") == "failed")
    out += ["## Uncertainty", "", f"- Outcome: **{report.outcome}**; confidence: **{report.confidence}**; execution status: `{report.execution_status}`",
            f"- Summary: {report.summary}", "", "Warnings:"]
    out += [f"- {w}" for w in report.warnings] or ["- none"]
    out += ["", "Disagreements:"] + ([f"- {d}" for d in report.disagreements] or ["- none"])
    out += ["", "Assumptions:"] + ([f"- {a}" for a in report.assumptions] or ["- none"])
    out += ["", "Coverage metrics (`quant_brain.core.research_evaluation.evaluate_report`, metric version "
            f"{scorecard['metric_version']}):", ""]
    out += _table(["metric", "numerator/denominator", "value"], coverage_rows(report, scorecard))
    out += [f"Scorecard also reports: invocation_count {auto['invocation_count']}, final_claim_count {auto['final_claim_count']}, "
            f"evidence_count {auto['evidence_count']}.", "",
            "### What was NOT verified", "",
            "- No model reasoned about any of this: every role output was scripted.",
            "- Claim truth was not independently checked; the 'verified' list is a scripted reviewer's list, not evidence of correctness.",
            "- Market data is synthetic; the RSI says nothing about the real stock. The independent recomputation only confirms the "
            "calculation code against the same synthetic closes.",
            "- No document was actually fetched; 'retrieved' means the simulated fetcher returned stand-in text, and the URLs are not real.",
            f"- Unverified claim ids: {', '.join(unverified) or 'none'}.",
            f"- Cited web evidence without server-retrieved text: {', '.join(no_text) or 'none'}.",
            f"- Cited evidence without a publication date: {', '.join(undated) or 'none'}.",
            f"- Sources whose retrieval failed: {', '.join(failed_sources) or 'none'}.",
            f"- Unresolved disagreements: {len(report.disagreements)}.", ""]

    events = [e for call in report.execution_trace for e in call.get("tool_events", [])]
    stages = list(dict.fromkeys(e["role"] for e in data["result"]["events"]))
    out += ["## Execution trace summary", "",
            f"- Model calls ({report.invocation_count}) in start order: {', '.join(data['calls'])}",
            f"- Stages in first-seen order: {', '.join(stages)}",
            f"- Persisted job events: {len(data['result']['events'])}; latency {data['latency_ms']:.0f} ms; estimated cost $0.00 (fake model)",
            f"- Observed MCP tool calls: {len(events)}", ""]
    out += _table(["role", "tool", "status", "has_error"],
                  [[call["role"], e.get("tool"), e.get("status"), e.get("has_error")]
                   for call in report.execution_trace for e in call.get("tool_events", [])])
    out += ["Synthetic provider calls:", ""]
    out += _table(["ticker", "period", "outcome", "rows"], [[c["ticker"], c["period"], c["outcome"], c["rows"]] for c in data["provider_calls"]])
    return "\n".join(out).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write the Markdown report here (default: stdout)")
    parser.add_argument("--json", type=Path, dest="json_path", help="write the raw report and scorecard as JSON")
    parser.add_argument("--depth", choices=("quick", "standard", "deep"), default="standard")
    parser.add_argument("--tickers", nargs="+", default=["TCS"], help="1-5 NSE symbols; all are treated as valid offline")
    parser.add_argument("--question", default=DEFAULT_QUESTION)
    args = parser.parse_args(argv)
    if not 1 <= len(args.tickers) <= 5:
        parser.error("--tickers takes 1 to 5 NSE symbols")

    run_date = datetime.now(timezone.utc).isoformat(timespec="seconds")
    commit = git_commit()
    with tempfile.TemporaryDirectory(prefix="fake-research-") as workdir:
        try:
            data = run_fake_report(args.question, args.tickers, args.depth, Path(workdir))
        except ValueError as exc:  # request validation (symbols, question length)
            parser.error(str(exc))
    markdown = render_markdown(data, run_date, commit)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown, encoding="utf-8")
    else:
        sys.stdout.write(markdown)
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"label": LABEL, "run_date_utc": run_date, "git_commit": commit, "job": data["job"],
                   "report": data["result"].get("report"), "scorecard": data.get("scorecard"),
                   "independent_recomputation": data.get("recomputed"), "provider_calls": data["provider_calls"],
                   "network_attempts": data["network_attempts"]}
        args.json_path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return 0 if data["job"]["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
