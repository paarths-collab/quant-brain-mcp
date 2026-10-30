"""Resource-bounded native PDF discovery/extraction worker; not an OS sandbox."""
import re

MAX_PDF_PAGES = 1000
MAX_SELECTED_PAGES = 100
MAX_SCAN_TEXT = 10_000_000
TITLE = re.compile(
    r"^(?:(?:audited|unaudited)\s+)?(?:(?:consolidated|standalone)\s+)?(?:interim\s+statement\s+of\s+financial\s+results|balance\s+sheets?|statements?\s+of\s+"
    r"(?:profit\s+and\s+loss|cash\s+flows?|income)|income\s+statements?)"
    r"(?:\s*\(contd\.?\))?(?:\s+(?:as\s+at|for\s+the\s+year\s+ended)\s+"
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s+20\d{2}|[A-Za-z]+\s+\d{1,2},?\s+20\d{2}|\d{1,2}\.\d{1,2}\.20\d{2}))?$", re.I)


# Only strip an explicit legal-name prefix; the suffix must still match TITLE
# exactly. The parser separately checks the caller's requested issuer name.
_ISSUER_PREFIX = re.compile(r"^(?:(?:[A-Z][A-Za-z0-9&.,'()\-]*|&)\s+){1,19}(?i:limited|ltd\.?)\s+")
_RESULTS_TITLE = re.compile(
    r'^(?:statement of )?(?:(?:audited|unaudited) )?(?:(?:consolidated|standalone) )?'
    r'(?:interim )?(?:statement of )?financial results(?: for the '
    r'(?:quarter|(?:three|six|nine|twelve|3|6|9|12) months?|half year|year)'
    r'(?: and (?:quarter|(?:three|six|nine|twelve|3|6|9|12) months?|half year|year))?'
    r' ended(?: [A-Za-z0-9,./ -]{1,50})?)?$', re.I)


def preflight(body):
    """Bound decoded page streams before PDFium builds native display objects."""
    import io
    from pypdf import PdfReader, apply_configuration
    from pypdf.generic import ArrayObject
    limit = 8 * 1024 * 1024
    with apply_configuration(maximum_declared_stream_length=limit,
        zlib_maximum_output_length=limit,lzw_maximum_output_length=limit,
        run_length_maximum_output_length=limit,array_based_stream_maximum_output_length=limit):
        reader=PdfReader(io.BytesIO(body),strict=False)
        if reader.is_encrypted: raise ValueError('encrypted PDF unsupported')
        if not 1 <= len(reader.pages) <= MAX_PDF_PAGES: raise ValueError('PDF page limit exceeded')
        total = 0
        for page in reader.pages:
            streams=page.get('/Contents')
            if streams is None: continue
            streams=streams.get_object()
            streams=streams if isinstance(streams,ArrayObject) else [streams]
            size=0
            for stream in streams:
                data=stream.get_object().get_data()
                size+=len(data)
                total+=len(data)
                if size>limit or total>64*1024*1024:
                    raise ValueError('decoded PDF stream budget exceeded')


def statement_titles(lines):
    titles = []
    for line in lines:
        normalized = re.sub(r"\s+", " ", line.strip())
        if TITLE.fullmatch(normalized) or _RESULTS_TITLE.fullmatch(normalized):
            titles.append(normalized)
            continue
        prefix = _ISSUER_PREFIX.match(normalized)
        if prefix and prefix.end() <= 200 and (TITLE.fullmatch(normalized[prefix.end():]) or _RESULTS_TITLE.fullmatch(normalized[prefix.end():])):
            titles.append(normalized[prefix.end():])
    return titles


def discover(body, requested_basis=None):
    import pypdfium2 as pdfium
    pdf = pdfium.PdfDocument(body)
    try:
        if not 1 <= len(pdf) <= MAX_PDF_PAGES:
            raise ValueError("automatic discovery supports at most 1000 source pages")
        candidates, identity_pages, size = [], [], 0
        for index in range(len(pdf)):
            page = pdf[index]
            textpage = page.get_textpage()
            try:
                text = textpage.get_text_bounded()
            finally:
                textpage.close()
                page.close()
            size += len(text)
            if size > MAX_SCAN_TEXT:
                raise ValueError("PDF discovery text limit exceeded")
            lines = [re.sub(r"\s+", " ", line.strip()) for line in text.splitlines() if line.strip()]
            compact = " ".join(lines)
            if re.search(r"To\s+(?:the\s+)?(?:Members|Shareholders)\s+of\b", compact, re.I) and re.search(r"Report on the Audit", compact, re.I):
                if len(identity_pages) >= 10:
                    raise ValueError("too many issuer identity covers")
                identity_pages.append({"page": index+1, "text": text[:20000],
                                       "bases": {b.lower() for b in re.findall(r"Report on the Audit of the (?:Ind AS )?(Consolidated|Standalone)", compact, re.I)}})
            # Some PDFs store their large title objects last. Inspect all lines,
            # then validate the visible header again after coordinate extraction.
            titles = statement_titles(lines)
            if not titles or re.search(r"notes to (?:the )?(?:consolidated|standalone)?\s*financial statements|independent auditor|we (?:have audited|communicate)", " ".join(lines[:12]), re.I):
                continue
            if re.search(r"convenience\s+translation", text, re.I):
                continue  # alternate currency/statement presentations are not merged
            bases = set(re.findall(r"\b(consolidated|standalone)\b", " ".join(titles), re.I))
            bases = {b.lower() for b in bases}
            candidates.append({"page": index+1, "basis": next(iter(bases)) if len(bases)==1 else None})
        known = {p["basis"] for p in candidates if p["basis"]}
        chosen = requested_basis or ("consolidated" if "consolidated" in known else "standalone" if "standalone" in known else None)
        selected = [p["page"] for p in candidates if p["basis"] == chosen]
        if not selected or len(selected) > MAX_SELECTED_PAGES:
            raise ValueError("no unambiguous bounded primary statement selection")
        identity = [p for p in identity_pages if chosen is None or chosen in p["bases"]]
        return selected, {"mode": "automatic", "method": "bounded_full_text_title_scan_v1",
                          "source_page_count": len(pdf), "scanned_pages": len(pdf),
                          "selected_pages": selected, "selected_basis": chosen,
                          "basis_policy": "caller_requested" if requested_basis else "prefer_explicit_consolidated_else_standalone",
                          "candidate_pages": [p["page"] for p in candidates],
                          "issuer_identity_pages": [p["page"] for p in identity],
                          "_issuer_identity_text": "\n".join(p["text"] for p in identity),
                          "limits": {"source_pages": MAX_PDF_PAGES, "selected_pages": MAX_SELECTED_PAGES, "scan_characters": MAX_SCAN_TEXT}}
    finally:
        pdf.close()


def extract(body, pages, basis):
    import io
    from pypdf import PdfReader
    import pdfplumber
    preflight(body)
    if pages is None:
        pages, selection = discover(body, basis)
    else:
        selection = {"mode": "explicit", "selected_pages": pages, "selected_basis": basis}
    reader = PdfReader(io.BytesIO(body), strict=False)
    if reader.is_encrypted:
        raise ValueError("encrypted PDF unsupported")
    selection["source_page_count"] = len(reader.pages)
    out, count = [], 0
    with pdfplumber.open(io.BytesIO(body)) as layout_pdf:
        for n in pages:
            if n > len(reader.pages):
                raise ValueError("PDF page out of range")
            currencies = []
            def visitor(text, cm, tm, font, size):
                if font and "rupee" in str(font.get("/BaseFont", "")).lower() and text.strip():
                    currencies.append("INR")
            plain = reader.pages[n-1].extract_text(visitor_text=visitor) or ""
            titles = statement_titles(plain.splitlines())
            interim = any('financial results' in title.lower() for title in titles)
            text = (layout_pdf.pages[n-1].extract_text(layout=True, **({"x_density": 4} if interim else {})) or "") if titles else plain
            text = "\n".join(line for line in text.splitlines() if line.strip())
            count += len(text)
            if count > 2_000_000:
                raise ValueError("PDF text limit exceeded")
            out.append({"page": n, "text": text, "font_currencies": sorted(set(currencies))})
        if out:
            out[0]["identity_text"] = (reader.pages[0].extract_text() or "")[:20000]
            out[0]["issuer_identity_text"] = selection.pop("_issuer_identity_text", "")
            out[0]["page_selection"] = selection
    return out


if __name__ == "__main__":
    import json, resource, sys
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768*1024*1024, 768*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU, (45, resource.getrlimit(resource.RLIMIT_CPU)[1]))
    try:
        options = json.loads(sys.argv[1])
        print(json.dumps(extract(sys.stdin.buffer.read(), options["pages"], options["basis"])))
    except ImportError:
        print(json.dumps({"error":"pdf_dependency_missing"}))
    except Exception:
        print(json.dumps({"error":"pdf_document_unsupported"}))
