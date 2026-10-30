"""Disposable subprocess for hostile PDF libraries and local OCR; no network."""
import base64
import io
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile

MAX_BYTES = 40 * 1024 * 1024
MAX_PAGES = 1000
MAX_OCR_PAGES = 20
MAX_PAGE_PIXELS = 20_000_000
MAX_TOTAL_PIXELS = 60_000_000
MAX_TEXT = 1_000_000


def process(request):
    body = base64.b64decode(request["body"], validate=True)
    repair, password, ocr, pages = (request[k] for k in ("repair", "password", "ocr", "pages"))
    result = {"status": "ready", "warnings": []}
    if repair or password is not None:
        try:
            import pikepdf
        except ImportError:
            return {"status": "needs_action", "reason": "Install optional pikepdf to repair or decrypt this PDF"}
        try:
            # pikepdf's recovery is best-effort; success is not a fidelity guarantee.
            with pikepdf.open(io.BytesIO(body), password=password or "", attempt_recovery=repair) as pdf:
                if not 1 <= len(pdf.pages) <= MAX_PAGES:
                    return {"status": "needs_action", "reason": "PDF page count exceeds the limit"}
                page_count = len(pdf.pages)
                output = io.BytesIO()
                pdf.save(output)
                derived = output.getvalue()
                if len(derived) > MAX_BYTES:
                    return {"status": "needs_action", "reason": "Derived PDF exceeds the size limit"}
                body = derived
        except Exception:
            return {"status": "needs_action", "reason": "Could not open or repair PDF; check the password and source"}
        result["page_map"] = [{"derived_page": n, "original_page": n} for n in range(1, page_count + 1)]
        result["derived_pdf_base64"] = base64.b64encode(body).decode("ascii")
        result["transformations"] = (["best_effort_pikepdf_rewrite"] if repair else ["pikepdf_decryption_rewrite"])
        result["warnings"].append("PDF rewrite is best effort; inspect the derived document against the original")
    if not ocr:
        return result
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return {"status": "needs_action", "reason": "Install optional pypdfium2 to render PDF pages for OCR"}
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return {"status": "needs_action", "reason": "Install the local Tesseract OCR executable and English language data"}
    try:
        pdf = pdfium.PdfDocument(body)
        try:
            count = len(pdf)
            if not 1 <= count <= MAX_PAGES:
                return {"status": "needs_action", "reason": "PDF page count exceeds the limit"}
            selected = pages if pages is not None else list(range(1, count + 1))
            if len(selected) > MAX_OCR_PAGES or any(p > count for p in selected):
                return {"status": "needs_action", "reason": "Select at most 20 valid PDF pages for OCR"}
            out, total_pixels, total_text = [], 0, 0
            for number in selected:
                page = pdf[number-1]
                try:
                    width, height = page.get_size()
                    # Account for renderer rounding before allocating the bitmap.
                    import math
                    pixels = math.ceil(width * 2) * math.ceil(height * 2)
                    total_pixels += pixels
                    if pixels <= 0 or pixels > MAX_PAGE_PIXELS or total_pixels > MAX_TOTAL_PIXELS:
                        return {"status": "needs_action", "reason": "PDF rendering pixel limit exceeded"}
                    bitmap = page.render(scale=2)
                    try:
                        image = bitmap.to_pil()
                        buf = io.BytesIO()
                        image.save(buf, format="PNG")
                    finally:
                        bitmap.close()
                finally:
                    page.close()
                with tempfile.TemporaryFile() as output:
                    run = subprocess.run([tesseract, "stdin", "stdout", "-l", "eng"], input=buf.getvalue(),
                                         stdout=output, stderr=subprocess.DEVNULL, timeout=45, check=False,
                                         env={"PATH": os.environ.get("PATH", os.defpath), "LANG": "C.UTF-8"})
                    if run.returncode:
                        return {"status": "needs_action", "reason": "Tesseract failed; check its installation and language data"}
                    output.seek(0)
                    text = output.read(MAX_TEXT + 1).decode("utf-8", errors="replace")
                if password and password in text:
                    text = text.replace(password, "[redacted]")
                total_text += len(text)
                if total_text > MAX_TEXT:
                    return {"status": "needs_action", "reason": "OCR text limit exceeded"}
                out.append({"page": number, "text": text, "status": "needs_review"})
        finally:
            pdf.close()
    except Exception:
        return {"status": "needs_action", "reason": "Unable to render or OCR PDF within resource limits; check password and source"}
    result.update(status="needs_review", ocr_candidates=out)
    result["warnings"].append("OCR is error-prone; review against the original. OCR text is not verified financial evidence")
    return result


if __name__ == "__main__":
    memory_limit = 768 * 1024 * 1024
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (memory_limit, memory_limit))
    else:
        # macOS maps system libraries in a vast address space; cap data instead.
        hard = resource.getrlimit(resource.RLIMIT_DATA)[1]
        cap = min(memory_limit, hard) if hard != resource.RLIM_INFINITY else memory_limit
        try:
            resource.setrlimit(resource.RLIMIT_DATA, (cap, cap))
        except (OSError, ValueError):
            pass  # Some macOS sandboxes disallow setting this limit.
    resource.setrlimit(resource.RLIMIT_CPU, (60, 60))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES, MAX_BYTES))
    try:
        request = json.load(sys.stdin)
        print(json.dumps(process(request)))
    except Exception:
        print(json.dumps({"status": "needs_action", "reason": "PDF preprocessing failed within resource limits"}))
