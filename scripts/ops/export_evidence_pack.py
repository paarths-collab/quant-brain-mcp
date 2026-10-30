#!/usr/bin/env python3
"""Export one completed research job's evidence as a JSON evidence pack, with an optional Markdown summary.

The pack is built only from FactService.get_run_evidence: nothing is recomputed, invented or
fetched. The JSON body carries a sha256 over its canonical form (sorted keys, no whitespace,
without the sha256 field itself), so a reader can detect later edits. The Markdown file is a
readable view of the same data. Jobs that are unknown, belong to another owner, or are not yet
completed produce no files and a non-zero exit.

The source database is never opened or written: its bytes (and any -wal file) are copied to a
private temporary directory, checked for a research_jobs table, and the copy is what the stores read.
Both output files are rendered in memory, staged next to their targets, and only then renamed
into place, so a failure leaves neither file behind.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from quant_brain.core.fact_service import FactService  # noqa: E402
from quant_brain.core.fact_store import FactStore, FactStoreError  # noqa: E402
from quant_brain.core.financial_facts import FactContractError  # noqa: E402
from quant_brain.core.research_store import ResearchStore  # noqa: E402

PACK_VERSION = "1.1"
SUPPORTED_VERSIONS = ("1.0", "1.1")
V11_KEYS = ("as_of", "run_metadata", "claim_states")  # added in pack version 1.1
DEFAULT_DB = "~/.local/share/quant-brain/research.sqlite3"
PROGRAM = "export_evidence_pack"
LIMITATIONS = [
    "Facts are caller-supplied. A fact's values are not checked against its source unless its extraction_status is 'verified'. Machine-extracted facts also remain unverified.",
    "verification_basis describes how claims were reviewed; 'model_review' means an automated model reviewed them. It is not independent verification of truth.",
    "Only facts and calculations linked to this research job are included. Anything else stored for the owner is absent.",
    "The sha256 detects edits to the pack body. It does not prove who created the pack.",
    "Nothing in this pack is investment advice or a recommendation to buy, sell or hold any security.",
]
PACK_KEYS = (
    "job_id", "status", "stage", "question", "tickers", "report_available",
    "evidence", "source_retrievals", "retrieval_counts", "claims", "verified_claim_ids",
    "verification_basis", "execution_trace", "warnings", "as_of", "run_metadata", "claim_states",
    "facts", "calculations", "fact_coverage",
)


class ExportError(Exception):
    """A refusal or failure with a one-line message for the user; nothing has been written."""


def _one_line(text: Any) -> str:
    return " ".join(str(text).split())


def resolve_db(arg: Path | None) -> Path:
    """Same resolution as the stores: explicit path, then QUANT_RESEARCH_DB, then the default."""
    return Path(arg or os.environ.get("QUANT_RESEARCH_DB", DEFAULT_DB)).expanduser()


# -- canonical JSON and verification --------------------------------------------------------

def canonical_bytes(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def pack_digest(pack: dict[str, Any]) -> str:
    """sha256 over the canonical JSON of the pack without its sha256 field."""
    return hashlib.sha256(canonical_bytes({k: v for k, v in pack.items() if k != "sha256"})).hexdigest()


def verify_pack(pack: dict[str, Any]) -> bool:
    """True when the digest matches the body. Version 1.0 packs (no as_of, run_metadata or
    claim_states) verify as they are; a 1.1 pack must carry those keys."""
    version = pack.get("pack_version")
    if version not in SUPPORTED_VERSIONS:
        return False
    if version == "1.1" and any(key not in pack for key in V11_KEYS):
        return False
    return isinstance(pack.get("sha256"), str) and pack["sha256"] == pack_digest(pack)


def build_pack(evidence: dict[str, Any], generated_at: datetime) -> dict[str, Any]:
    pack: dict[str, Any] = {
        "pack_version": PACK_VERSION,
        "generated_at": generated_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
    }
    pack.update({key: evidence[key] for key in PACK_KEYS})
    pack["limitations"] = list(LIMITATIONS)
    pack["sha256"] = pack_digest(pack)
    return pack


# -- Markdown -----------------------------------------------------------------------------

def _cell(value: Any) -> str:
    text = "—" if value is None else str(value)
    return _one_line(text).replace("|", "\\|")


def _table(header: list[str], body: list[list[Any]]) -> list[str]:
    if not body:
        return ["_none_", ""]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in body]
    return lines + [""]


def _absent(pack: dict[str, Any]) -> str:
    """What to say for a null section: 'not available' without a report, 'none recorded' with one."""
    return "none recorded" if pack["report_available"] else "not available (no report)"


def _missing(pack: dict[str, Any]) -> str:
    """Like _absent, but says so when the pack predates the field (version 1.0)."""
    if pack.get("pack_version") == "1.0":
        return "not recorded in pack version 1.0"
    return _absent(pack)


def _retrieval_state(pack: dict[str, Any], item: dict[str, Any]) -> str:
    if str(item["url"]).startswith("urn:"):
        return "n/a (tool evidence, not a document)"
    record = (pack["source_retrievals"] or {}).get(item["id"])
    if record is None:
        return "no retrieval record"
    return record["status"] + (f": {record['reason']}" if record.get("reason") else "")


def render_markdown(pack: dict[str, Any]) -> str:
    out = [f"# Research evidence pack: job {pack['job_id']}", "",
           "This summary is generated from the JSON pack and adds no data. The JSON file is the source of truth.", "",
           f"- Pack version {pack['pack_version']}; generated (UTC) {pack['generated_at']}",
           f"- sha256 of the JSON body: `{pack['sha256']}`",
           f"- Status: `{pack['status']}`; stage `{pack['stage']}`; report available: {'yes' if pack['report_available'] else 'no'}",
           f"- Question: {_one_line(pack['question'])}",
           f"- Tickers: {', '.join(pack['tickers'])}", "", "## Limitations", ""]
    out += [f"- {line}" for line in pack["limitations"]] + [""]

    out += ["## Sources", ""]
    if pack["evidence"] is None:
        out += [f"_{_absent(pack)}_", ""]
    else:
        out += _table(["id", "type", "title", "url", "published_at", "retrieved_at", "retrieval"],
                      [[e["id"], e["source_type"], e["title"], e["url"], e["published_at"], e["retrieved_at"],
                        _retrieval_state(pack, e)] for e in pack["evidence"]])
    counts = pack["retrieval_counts"]
    if counts:
        out += ["Retrieval counts: " + ", ".join(f"{k} {v}" for k, v in counts.items()), ""]

    basis = pack["verification_basis"]
    out += ["## Claims and verification", "",
            f"- Verification basis: `{basis}`" if basis else f"- Verification basis: {_absent(pack)}",
            f"- Verified claim ids: {', '.join(pack['verified_claim_ids'] or []) or 'none'}", ""]
    verified = set(pack["verified_claim_ids"] or [])
    out += _table(["id", "kind", "verified", "evidence", "method", "text"],
                  [[c["id"], c["kind"], "yes" if c["id"] in verified else "NO", ", ".join(c["evidence_ids"]),
                    c["method"], c["text"]] for c in pack["claims"] or []])

    out += ["### Claim states", ""]
    states = pack.get("claim_states")
    if states is None:
        out += [f"- {_missing(pack)}", ""]
    else:
        out += _table(["claim", "state", "reasons", "evidence retrieval"],
                      [[cid, s["state"], "; ".join(s["reasons"]) or "none",
                        ", ".join(f"{k}: {v}" for k, v in s["evidence_retrieval"].items()) or "none"]
                       for cid, s in states.items()])

    out += ["## Facts", "", "Values are shown as stored: raw text as extracted, then the normalized value in ones.", ""]
    fact_rows = []
    for view in pack["facts"]:
        fact = view["fact"]
        # A stored value of "0" is a confirmed zero: show it as 0, never as missing.
        value = fact["value"] if fact["value"] is not None else "missing"
        fact_rows.append([fact["id"], fact["entity_id"], fact["metric"],
                          f"{fact['period_start']} to {fact['period_end']}", fact["basis"],
                          fact["raw_value"], fact["raw_unit"], view["normalized_value"],
                          value, view["missing_reason"], fact["source_id"], fact["extraction_status"]])
    out += _table(["id", "entity", "metric", "period", "basis", "raw value", "raw unit", "normalized value",
                   "value", "missing reason", "source", "extraction"], fact_rows)

    out += ["## Calculations", ""]
    if not pack["calculations"]:
        out += ["_No calculation linked to this job._", ""]
    for calc in pack["calculations"]:
        out += [f"### {calc['id']}", "",
                f"- Operation: `{calc['operation']}`; value {calc['value']} {calc['output_unit']}",
                f"- Checks passed: {', '.join(calc['checks_passed']) or 'none'}",
                f"- Warnings: {'; '.join(calc['warnings']) or 'none'}", ""]
        out += _table(["fact id", "metric", "raw value", "raw unit", "normalized value", "period", "basis"],
                      [[i.get("fact_id"), i.get("metric"), i.get("raw_value"), i.get("raw_unit"),
                        i.get("normalized_value"), f"{i.get('period_start')} to {i.get('period_end')}", i.get("basis")]
                       for i in calc["inputs"]])

    cov = pack["fact_coverage"]
    out += ["## Coverage", "",
            f"- Facts with a value: {cov['with_value']}/{cov['total']} "
            f"(coverage {cov['coverage'] if cov['coverage'] is not None else 'unknown, no facts'})",
            f"- Missing: {cov['missing']}", ""]
    out += _table(["fact id", "missing reason"], [[k, v] for k, v in cov["missing_reasons"].items()])

    out += ["## Uncertainty and warnings", ""]
    if pack["warnings"] is None:
        out += [f"- {_absent(pack)}"]
    else:
        out += [f"- {w}" for w in pack["warnings"]] or ["- none recorded"]
    out += ["", "## Run metadata and not checked", ""]
    out += [f"- Report as_of: {pack['as_of']}" if pack.get("as_of") else f"- Report as_of: {_missing(pack)}"]
    meta = pack.get("run_metadata")
    if meta is None:
        out += [f"- Run metadata: {_missing(pack)}", ""]
    else:
        out += [f"- Model invocations: {meta.get('invocation_count')} of at most {meta.get('max_invocations')}",
                f"- Cost: not reported (basis: {meta.get('cost_basis', 'not recorded')})", "", "Not checked:"]
        out += [f"- Not checked: {item}" for item in meta.get("not_checked", [])] or\
               ["- Not checked: the report lists no items"]
        out += [""]
    out += ["## Execution trace", ""]
    if pack["execution_trace"] is None:
        out += [f"- {_absent(pack)}", ""]
    else:
        out += [f"- {len(pack['execution_trace'])} trace entries; the JSON pack holds the full trace.", ""]
    return "\n".join(out).rstrip() + "\n"


# -- source database: copied, never opened ----------------------------------------------------

def snapshot_database(db: Path, workdir: Path) -> Path:
    """Copy a research database (and its -wal, if any) into workdir; the original is never opened.

    Opening even read-only can create -wal/-shm files beside the original, so the source is
    only read as bytes. The copy must already contain research_jobs, and it is the copy that the
    stores read. Run the export while the app is idle: a copy taken mid-write may be refused as
    unreadable instead of being exported.
    """
    if not db.is_file():
        raise ExportError(f"database not found: {db}")
    target = workdir / "research.sqlite3"
    sources = [(db, target)]
    wal = Path(f"{db}-wal")
    if wal.is_file():
        sources.append((wal, Path(f"{target}-wal")))
    try:
        for source, copy in sources:
            with open(source, "rb") as src, open(copy, "xb") as dst:
                shutil.copyfileobj(src, dst)
    except OSError as exc:
        raise ExportError(f"cannot read database: {db}: {_one_line(exc.strerror or exc)}") from exc
    try:
        connection = sqlite3.connect(target)
        try:
            table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name IN ('research_jobs', 'filing_runs')"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise ExportError(f"not a research database: {db}: {_one_line(exc)}") from exc
    if table is None:
        raise ExportError(f"not a research database (no research_jobs table): {db}")
    return target


# -- output files: stage both, then commit both ----------------------------------------------

def _unlink_quiet(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _check_target(path: Path, label: str, force: bool) -> None:
    if "\0" in str(path):
        raise ExportError(f"{label} path contains a NUL byte")
    if not path.parent.is_dir():
        raise ExportError(f"{label} directory does not exist: {path.parent}")
    if path.is_dir():
        raise ExportError(f"{label} path is a directory: {path}")
    if path.exists() and not force:
        raise ExportError(f"refusing to overwrite {path}; pass --force to replace it")


def _stage(path: Path, text: str) -> Path:
    """Write text to a temporary file in the target's directory (not yet visible under its name)."""
    descriptor, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
    except BaseException:
        _unlink_quiet(Path(temp))
        raise
    return Path(temp)


def _commit(staged: list[tuple[Path, Path]], force: bool) -> None:
    """Rename every staged file into place, or none: a failed step undoes the earlier ones."""
    done: list[tuple[Path, bytes | None]] = []
    try:
        for temp, final in staged:
            previous = final.read_bytes() if force and final.exists() else None
            if force:
                os.replace(temp, final)
            else:
                os.link(temp, final)  # fails if the path appeared meanwhile: never overwrite silently
            done.append((final, previous))
    except BaseException:
        for final, previous in reversed(done):
            if previous is not None:
                final.write_bytes(previous)
            else:
                _unlink_quiet(final)
        raise
    finally:
        for temp, _ in staged:
            _unlink_quiet(temp)


# -- CLI ----------------------------------------------------------------------------------

def _run(args: argparse.Namespace) -> int:
    targets = [(args.out, "output")] + ([(args.markdown, "markdown")] if args.markdown is not None else [])
    for path, label in targets:
        _check_target(path, label, args.force)

    with tempfile.TemporaryDirectory(prefix="export-evidence-pack-") as workdir:
        copy = snapshot_database(resolve_db(args.db), Path(workdir))
        try:
            service = FactService(store=FactStore(copy), research_store=ResearchStore(copy))
            evidence = service.get_run_evidence(args.owner.strip(), args.job_id.strip())
        except FactContractError as exc:  # includes "research job not found", identical for other owners
            raise ExportError(exc.message) from exc
        except FactStoreError as exc:
            raise ExportError(f"research database is corrupted: {_one_line(exc)}") from exc

    if evidence["status"] != "completed":
        raise ExportError(f"job {args.job_id.strip()} is not completed (status: {evidence['status']}); "
                          "no evidence pack written")

    pack = build_pack(evidence, datetime.now(timezone.utc))
    pack_text = json.dumps(pack, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    staged: list[tuple[Path, Path]] = []
    try:
        staged.append((_stage(args.out, pack_text), args.out))
        if args.markdown is not None:
            staged.append((_stage(args.markdown, render_markdown(pack)), args.markdown))
    except BaseException:
        for temp, _ in staged:
            _unlink_quiet(temp)
        raise
    _commit(staged, args.force)
    sys.stdout.write(f"wrote evidence pack {args.out} (sha256 {pack['sha256']})\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=None,
                        help="research SQLite file, opened read-only (default: QUANT_RESEARCH_DB, else "
                             "~/.local/share/quant-brain/research.sqlite3)")
    parser.add_argument("--owner", required=True, help="owner the job belongs to")
    parser.add_argument("--job-id", required=True, help="research job id")
    parser.add_argument("--out", type=Path, required=True, help="JSON evidence pack to write")
    parser.add_argument("--markdown", type=Path, default=None, help="optional Markdown summary to write")
    parser.add_argument("--force", action="store_true", help="overwrite existing output files")
    args = parser.parse_args(argv)

    if not args.owner.strip():
        parser.error("--owner must not be empty")
    if not args.job_id.strip():
        parser.error("--job-id must not be empty")
    try:
        if args.markdown is not None and args.markdown.resolve() == args.out.resolve():
            parser.error("--markdown and --out must be different files")
        return _run(args)
    except FileExistsError:
        message = "an output file appeared while exporting; existing files were not overwritten"
    except ExportError as exc:
        message = str(exc)
    except (OSError, ValueError, sqlite3.Error) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
        message = f"could not complete export: {_one_line(detail)}"
    sys.stderr.write(f"{PROGRAM}: error: {_one_line(message)}\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
