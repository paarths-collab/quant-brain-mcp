"""Optional, isolated preprocessing for PDFs. OCR text is review-only.

Neither this module nor its worker persists a password. Callers must retain the
original bytes and must not treat OCR candidates as verified financial facts.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

MAX_BYTES = 40 * 1024 * 1024
MAX_OCR_PAGES = 20
TIMEOUT_SECONDS = 70


def preprocess_pdf(body: bytes, *, repair: bool = False, ocr: bool = False,
                   password: str | None = None, pages: list[int] | None = None) -> dict:
    """Return bounded derived material and provenance, or a sanitized action.

    ``repair`` and password-based decryption require optional pikepdf. OCR uses
    pypdfium2 and a locally installed Tesseract executable; only explicitly
    selected pages (or every page of a PDF with at most 20 pages) are rendered.
    The returned ``derived_pdf`` is bytes, not a receipt; omit it from JSON or
    storage unless deliberately handling derived documents. OCR candidates
    always require manual review and are never passed into the fact parser.
    """
    if os.environ.get('QUANT_PDF_ENABLED', '1') != '1':
        return {'status':'needs_action','reason':'Native PDF processing is disabled by the operator','code':'pdf_processing_disabled'}
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BYTES or not body.startswith(b"%PDF-"):
        raise ValueError("PDF must start with %PDF- and contain at most 40 MiB")
    if type(repair) is not bool or type(ocr) is not bool:
        raise ValueError("repair and ocr must be booleans")
    if password is not None and (not isinstance(password, str) or len(password) > 1024):
        raise ValueError("password must be a string of at most 1024 characters")
    if pages is not None and (not isinstance(pages, list) or not 1 <= len(pages) <= MAX_OCR_PAGES
                              or any(type(p) is not int or p < 1 for p in pages)
                              or len(set(pages)) != len(pages)):
        raise ValueError("pages must contain 1 to 20 distinct positive page numbers")
    if pages is not None and not ocr:
        raise ValueError("pages are only used for OCR")
    if not repair and not ocr and password is None:
        raise ValueError("request repair, OCR, or password-based decryption")
    original_hash = hashlib.sha256(body).hexdigest()
    request = json.dumps({"body": base64.b64encode(body).decode("ascii"), "repair": repair,
                          "ocr": ocr, "password": password, "pages": pages}).encode()
    worker = str(Path(__file__).with_name("document_processing_worker.py"))
    if os.name != "posix":
        return {"status": "needs_action", "reason": "PDF preprocessing requires POSIX resource controls", "original_sha256": original_hash}
    if sys.platform == "darwin":
        try:
            subprocess.run(["/bin/ps", "-A", "-o", "pgid=,rss="], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=3, check=True)
        except (OSError, subprocess.SubprocessError):
            return {"status": "needs_action", "reason": "PDF processing requires process memory monitoring, which is unavailable on this host", "original_sha256": original_hash}
    proc = subprocess.Popen([sys.executable, '-I', worker], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, start_new_session=True,
                            env={"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8"})
    stopped = threading.Event()
    memory_failed = threading.Event()
    def monitor_memory():
        # macOS rejects RLIMIT_AS in some sandboxes. Sum the resident memory of
        # the worker's process group, including OCR children, and kill on breach.
        while not stopped.wait(0.1):
            try:
                output = subprocess.run(["/bin/ps", "-A", "-o", "pgid=,rss="], capture_output=True,
                                        timeout=3, check=True).stdout.decode("ascii")
                rss = sum(int(row[1]) for line in output.splitlines()
                          if len(row := line.split()) == 2 and int(row[0]) == proc.pid)
                if rss > 768 * 1024:
                    raise MemoryError
            except Exception:
                memory_failed.set()
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                return
    monitor = None
    if sys.platform == "darwin":
        monitor = threading.Thread(target=monitor_memory, daemon=True)
        monitor.start()
    try:
        stdout, _ = proc.communicate(request, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        stopped.set()
        return {"status": "needs_action", "reason": "PDF preprocessing exceeded its time limit",
                "original_sha256": original_hash}
    stopped.set()
    if monitor:
        monitor.join(timeout=4)
    if memory_failed.is_set():
        return {"status": "needs_action", "reason": "PDF preprocessing exceeded its memory limit or memory monitoring failed", "original_sha256": original_hash}
    if proc.returncode != 0:
        return {"status": "needs_action", "reason": "PDF preprocessing failed within resource limits",
                "original_sha256": original_hash}
    try:
        result = json.loads(stdout)
        if "derived_pdf_base64" in result:
            result["derived_pdf"] = base64.b64decode(result.pop("derived_pdf_base64"), validate=True)
            if len(result["derived_pdf"]) > MAX_BYTES:
                raise ValueError("derived document too large")
            result["derived_sha256"] = hashlib.sha256(result["derived_pdf"]).hexdigest()
    except (ValueError, TypeError, KeyError):
        return {"status": "needs_action", "reason": "PDF preprocessing returned invalid output",
                "original_sha256": original_hash}
    if "ocr_candidates" in result:
        canonical = json.dumps(result["ocr_candidates"], sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        result["ocr_sha256"] = hashlib.sha256(canonical).hexdigest()
    result["original_sha256"] = original_hash
    return result
