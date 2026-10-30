#!/usr/bin/env python3
"""Privately preprocess a local PDF; password input is never a CLI argument."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import stat
import sys
import warnings
from pathlib import Path

# Permit execution by path without installing the project.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from quant_brain.core.document_processing import MAX_BYTES, preprocess_pdf


def _write_new(directory: Path, name: str, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(directory / name, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
    except BaseException:
        try:
            (directory / name).unlink()
        except OSError:
            pass
        raise


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Privately repair, decrypt or OCR a PDF for review")
    parser.add_argument("--input", required=True, help="Local PDF to process")
    parser.add_argument("--output-directory", required=True, help="Private directory for output files")
    parser.add_argument("--repair", action="store_true", help="Attempt a best-effort PDF rewrite")
    parser.add_argument("--ocr", action="store_true", help="Produce review-only OCR text")
    parser.add_argument("--pages", type=int, nargs="+", help="Original PDF page numbers to OCR (at most 20)")
    parser.add_argument("--decrypt", action="store_true", help="Prompt securely for the PDF password")
    args = parser.parse_args(argv)
    if not (args.repair or args.ocr or args.decrypt):
        parser.error("select at least one of --repair, --ocr, or --decrypt")
    if args.pages is not None and not args.ocr:
        parser.error("--pages requires --ocr")
    password = None
    if args.decrypt:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("PDF password: ")
        except (getpass.GetPassWarning, EOFError, OSError):
            print("status: needs_action; secure password input is unavailable", file=sys.stderr)
            return 1
    try:
        with open(args.input, "rb") as source:
            body = source.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("source exceeds the limit")
        result = preprocess_pdf(body, repair=args.repair, ocr=args.ocr, password=password, pages=args.pages)
    except (OSError, ValueError):
        print("status: needs_action; input or preprocessing request could not be read", file=sys.stderr)
        return 1
    finally:
        password = None
    if result["status"] == "needs_action":
        reason = result.get("reason", "")
        if "pikepdf" in reason:
            action = "install optional pikepdf"
        elif "Tesseract" in reason:
            action = "install or configure local Tesseract"
        elif "memory" in reason:
            action = "enable process memory controls"
        else:
            action = "check the source, password, and resource limits"
        print(f"status: needs_action; {action}; no output files created")
        return 1
    directory = Path(args.output_directory)
    created = []
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = directory.stat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o077 or directory.is_symlink():
            raise OSError("output directory must be private and not a symlink")
        files = {"original.pdf": body}
        if "derived_pdf" in result:
            files["derived.pdf"] = result["derived_pdf"]
        if "ocr_candidates" in result:
            # JSON preserves page boundaries and the exact hashed candidate data.
            files["ocr-review.json"] = json.dumps(result["ocr_candidates"], ensure_ascii=False,
                                                   sort_keys=True, indent=2).encode("utf-8") + b"\n"
        manifest = {key: result[key] for key in ("status", "original_sha256", "derived_sha256", "ocr_sha256",
                    "transformations", "page_map", "warnings") if key in result}
        if "ocr-review.json" in files:
            manifest["ocr_original_pages"] = [item["page"] for item in result["ocr_candidates"]]
            manifest["ocr_review_file_sha256"] = hashlib.sha256(files["ocr-review.json"]).hexdigest()
        files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"
        for name, contents in files.items():
            _write_new(directory, name, contents)
            created.append(name)
    except (OSError, ValueError):
        # Remove only files this invocation created; never overwrite or remove pre-existing data.
        for name in created:
            try:
                (directory / name).unlink()
            except OSError:
                pass
        print("status: needs_action; output directory is not private or output files already exist", file=sys.stderr)
        return 1
    print(f"status: {result['status']}; original: 1; derived: {int('derived_pdf' in result)}; OCR pages: {len(result.get('ocr_candidates', []))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
