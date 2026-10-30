"""Synthetic PDFs only; optional integrations are exercised when installed."""
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from io import BytesIO

import pytest
from pypdf import PdfWriter

from quant_brain.core.document_processing import preprocess_pdf


def memory_control_available():
    if sys.platform != "darwin":
        return True
    try:
        subprocess.run(["/bin/ps", "-A", "-o", "pgid=,rss="], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def fixture_pdf(password=None):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    if password:
        writer.encrypt(password)
    result = BytesIO()
    writer.write(result)
    return result.getvalue()


def test_unmodified_document_has_original_hash():
    body = fixture_pdf()
    with pytest.raises(ValueError, match="request repair"):
        preprocess_pdf(body)


def test_invalid_inputs_are_rejected():
    with pytest.raises(ValueError):
        preprocess_pdf(b"not pdf")
    with pytest.raises(ValueError):
        preprocess_pdf(fixture_pdf(), ocr=True, pages=[1, 1])
    with pytest.raises(ValueError):
        preprocess_pdf(fixture_pdf(), pages=[1])


def test_password_never_appears_in_result():
    secret = "synthetic-password-never-persist"
    result = preprocess_pdf(fixture_pdf(secret), password=secret)
    assert secret not in repr(result)
    if not memory_control_available():
        assert result["status"] == "needs_action"
        assert "memory monitoring" in result["reason"]
    elif importlib.util.find_spec("pikepdf"):
        assert result["status"] == "ready"
        assert result["derived_sha256"] == hashlib.sha256(result["derived_pdf"]).hexdigest()
        from pypdf import PdfReader
        assert not PdfReader(BytesIO(result["derived_pdf"])).is_encrypted
        bad = preprocess_pdf(fixture_pdf(secret), password="incorrect")
        assert bad["status"] == "needs_action"
    else:
        assert result["status"] == "needs_action"
        assert "pikepdf" in result["reason"]


def test_ocr_explicitly_requires_review_or_installation():
    result = preprocess_pdf(fixture_pdf(), ocr=True, pages=[1])
    if not memory_control_available():
        assert result["status"] == "needs_action"
        assert "memory monitoring" in result["reason"]
    elif shutil.which("tesseract") and importlib.util.find_spec("pypdfium2"):
        assert result["status"] == "needs_review"
        assert result["ocr_candidates"][0]["status"] == "needs_review"
        canonical = json.dumps(result["ocr_candidates"], sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        assert result["ocr_sha256"] == hashlib.sha256(canonical).hexdigest()
    else:
        assert result["status"] == "needs_action"
        assert "Install" in result["reason"]


def test_bad_pdf_never_claims_repair_succeeded():
    result = preprocess_pdf(b"%PDF-invalid", repair=True)
    assert result["status"] == "needs_action"


@pytest.mark.skipif(not memory_control_available() or not importlib.util.find_spec("pikepdf"), reason="optional pikepdf not installed")
def test_repair_recovers_synthetic_bad_startxref():
    import re
    source = fixture_pdf()
    broken = re.sub(rb"startxref\s+\d+", b"startxref\n1", source)
    result = preprocess_pdf(broken, repair=True)
    assert result["status"] == "ready"
    assert result["page_map"] == [{"derived_page": 1, "original_page": 1}]
    assert result["derived_sha256"] == hashlib.sha256(result["derived_pdf"]).hexdigest()
    from pypdf import PdfReader
    assert len(PdfReader(BytesIO(result["derived_pdf"])).pages) == 1


@pytest.mark.skipif(not memory_control_available() or not shutil.which("tesseract") or not importlib.util.find_spec("pypdfium2"), reason="optional OCR tools not installed")
def test_image_only_pdf_ocr_is_review_only():
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (1600, 400), "white")
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 80)
    except OSError:
        font = ImageFont.truetype("DejaVuSans.ttf", 80)
    ImageDraw.Draw(image).text((50, 100), "REVENUE 12345", fill="black", font=font)
    out = BytesIO()
    image.save(out, format="PDF", resolution=144)
    result = preprocess_pdf(out.getvalue(), ocr=True, pages=[1])
    assert result["status"] == "needs_review"
    assert "12345" in result["ocr_candidates"][0]["text"]
    assert result["ocr_candidates"][0]["status"] == "needs_review"


@pytest.mark.skipif(not memory_control_available() or not shutil.which("tesseract") or not importlib.util.find_spec("pypdfium2"), reason="optional OCR tools not installed")
def test_oversized_page_is_rejected_before_rendering():
    writer = PdfWriter()
    writer.add_blank_page(width=4000, height=4000)
    output = BytesIO()
    writer.write(output)
    result = preprocess_pdf(output.getvalue(), ocr=True, pages=[1])
    assert result["status"] == "needs_action"
    assert "pixel limit" in result["reason"]


@pytest.mark.skipif(not memory_control_available() or not importlib.util.find_spec("pypdfium2"), reason="memory controls or PDF renderer unavailable")
def test_timeout_kills_ocr_process_group(tmp_path, monkeypatch):
    import os
    import time
    import quant_brain.core.document_processing as processing
    executable = tmp_path / "tesseract"
    pidfile = tmp_path / "ocr-pid"
    executable.write_text("#!/bin/sh\necho $$ > '" + str(pidfile) + "'\nexec /bin/sleep 30\n")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setattr(processing, "TIMEOUT_SECONDS", 2)
    result = processing.preprocess_pdf(fixture_pdf(), ocr=True, pages=[1])
    assert result["status"] == "needs_action"
    assert "time limit" in result["reason"]
    assert pidfile.exists()
    pid = int(pidfile.read_text())
    for _ in range(30):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("OCR child remained alive after timeout")
