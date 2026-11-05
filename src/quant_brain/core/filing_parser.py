"""Bounded, deterministic document extraction for Indian and US company filings.

No LLM, guessed currency, OCR, cross-filing 'latest' merge or custom XBRL tags.
Extracted facts remain unverified: source binding is not an audit of the issuer.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence

PARSER_VERSION = "3.3"
MAX_TEXT_BYTES = 20 * 1024 * 1024
MAX_BYTES = 40 * 1024 * 1024  # PDF acquisition ceiling; text formats retain 20 MiB
MAX_FACTS = 250
METRICS = {
    "revenues": "revenue", "salesrevenuenet": "revenue",
    "revenuefromcontractwithcustomerexcludingassessedtax": "revenue",
    "revenuefromcontractwithcustomerincludingassessedtax": "revenue_including_tax",
    "netincomeloss": "net_income", "profitloss": "profit_including_nci",
    "operatingincomeloss": "operating_income", "assets": "total_assets",
    "liabilities": "total_liabilities", "stockholdersequity": "stockholders_equity",
    "cashandcashequivalentsatcarryingvalue": "cash_and_equivalents",
    "netcashprovidedbyusedinoperatingactivities": "operating_cash_flow",
    "netcashprovidedbyusedininvestingactivities": "investing_cash_flow",
    "netcashprovidedbyusedinfinancingactivities": "financing_cash_flow",
    "researchanddevelopmentexpense": "research_and_development",
    "grossprofit": "gross_profit", "costofrevenue": "cost_of_revenue",
    "costofgoodsandservicessold": "cost_of_revenue",
    "earningspersharebasic": "basic_eps", "earningspersharediluted": "diluted_eps",
}
INSTANT_METRICS = {"total_assets", "total_liabilities", "stockholders_equity", "cash_and_equivalents"}
PER_SHARE_METRICS = {"basic_eps", "diluted_eps"}
PDF_METRICS = {
    "revenue from operations": "revenue", "revenues": "revenue", "revenue": "revenue",
    "net sales": "revenue", "total net sales": "revenue", "total revenue": "revenue",
    "net income": "net_income", "profit for the year": "net_income",
    "profit for the period": "net_income", "profit after tax": "profit_after_tax",
    "operating income": "operating_income", "total assets": "total_assets",
    "total liabilities": "total_liabilities",
    "total equity": "stockholders_equity", "cash and cash equivalents": "cash_and_equivalents",
    "net cash flow from operating activities": "operating_cash_flow",
    "net cash generated from operating activities": "operating_cash_flow",
    "net cash provided by operating activities": "operating_cash_flow",
    "net cash from operating activities": "operating_cash_flow",
    "net cash flow used in investing activities": "investing_cash_flow",
    "net cash flow from investing activities": "investing_cash_flow",
    "net cash flow used in financing activities": "financing_cash_flow",
    "net cash flow from financing activities": "financing_cash_flow",
    "research and development expense": "research_and_development",
    "research and development expenses": "research_and_development",
    "gross profit": "gross_profit", "cost of revenue": "cost_of_revenue",
}
REVENUE_COMPONENTS = {
    "revenue from sale of products": "revenue_products",
    "revenue from sale of services": "revenue_services",
    "other operating revenue": "revenue_other_operating",
}
# Minus-like characters seen in filings, including full-width and small forms.
_SIGNS = "-−–—‐‑‒―－﹣⁻₋⸺⸻"
_S = re.escape(_SIGNS)
_DIGITS = r"(?:[0-9][0-9,]*(?:\.[0-9]+)?|\.[0-9]+)"
_NUMBER = re.compile(r"(?<![A-Za-z0-9,])(?<![0-9]\.)(?:\(\s*[" + _S + r"]?" + _DIGITS + r"\s*\)?|[" + _S + r"]?" + _DIGITS
                     + r"\)?[" + _S + r"]?|[" + _S + r"])(?![A-Za-z0-9]|\.[0-9])")
# Symbols that may sit between a number and a sign or bracket in a printed cell.
_CELL_FILLER = set(" \t\u00a0\u2009\u202f$₹€£¥*†‡")
_MONTHS = "January February March April May June July August September October November December".split()
_MONTH_RE = "(?:" + "|".join(_MONTHS) + ")"


def timestamp(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, (str, datetime)):
        raise ValueError("timestamps must be timezone-aware ISO strings or datetimes")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamps must include a timezone")
    return parsed.astimezone(timezone.utc)


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _json_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out: raise ValueError("duplicate JSON keys are ambiguous")
        out[key] = value
    return out


def _number(raw: str) -> Decimal | None:
    raw = raw.strip()
    if raw and all(ch in _SIGNS for ch in raw):
        return None
    if raw.endswith(tuple(_SIGNS)):
        raise ValueError("trailing minus is ambiguous")
    if raw.startswith('(') != raw.endswith(')'):
        raise ValueError("unbalanced numeric parentheses")
    parenthesized = raw.startswith('(')
    text = raw[1:-1].strip() if parenthesized else raw
    text = text.translate(str.maketrans({sign: '-' for sign in _SIGNS}))
    if not re.fullmatch(r'-?(?:[0-9][0-9,]*(?:\.[0-9]+)?|\.[0-9]+)', text):
        raise ValueError("unsupported numeric token")
    if parenthesized and text.startswith('-'):
        raise ValueError("double negative is ambiguous")
    value = Decimal(text.replace(',', ''))
    return -abs(value) if parenthesized else value


def _cell_number(line: str, match: re.Match, limit: float) -> Decimal | None:
    """Parse a column token, refusing signs or brackets printed beside it.

    Cells such as '($ 10 )', '10   )' or '- 10' split the sign from the digits;
    reading only the digits would silently flip a negative value to positive.
    The scan stays inside the token's own column (``limit`` characters) and
    stops at any other numeric token, so a neighbouring '(20)' is not a stray.
    """
    value = _number(match.group())
    tokens = [m.span() for m in _NUMBER.finditer(line) if m.span() != match.span()]
    for step, i in ((-1, match.start() - 1), (1, match.end())):
        while 0 <= i < len(line) and line[i] in _CELL_FILLER and abs(i - (match.start() if step < 0 else match.end())) < limit:
            i += step
        if not (0 <= i < len(line)) or any(a <= i < b for a, b in tokens):
            continue
        if line[i] in "()" or line[i] in _SIGNS:
            raise ValueError("sign or bracket separated from the number")
    return value


@dataclass
class ParsedFiling:
    snapshot: SourceSnapshot
    market: str
    entity_id: str
    entity_name: str
    facts: list[FinancialFact] = field(default_factory=list)
    excerpts: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    parser: str = ""
    page_selection: dict = field(default_factory=dict)
    derivations: dict = field(default_factory=dict)


def _add(result: ParsedFiling, *, metric: str, definition: str, value: Decimal | None,
         raw: str, scale: str, currency: str, start: date, end: date, basis: str,
         locator: str, excerpt: str, available_at: datetime | None, fiscal: str,
         period_type: str = "duration", kind: str = "monetary", fiscal_year: int | None = None) -> None:
    identity = f"{PARSER_VERSION}|{result.snapshot.id}|{result.entity_id}|{metric}|{start}|{end}|{basis}|{currency}|{locator}"
    fid = "fact-" + hashlib.sha256(identity.encode()).hexdigest()
    fact = FinancialFact(
        id=fid, entity_id=result.entity_id, metric=metric, metric_definition=definition,
        value=value, missing_reason="source displays a dash; no numeric value established" if value is None else None,
        scale=scale, kind=kind, currency=currency, raw_value=raw,
        raw_unit=f"{currency}/share" if kind == "per_share" else f"{currency} {scale}",
        period_start=start, period_end=end, period_type=period_type,
        fiscal_convention=fiscal, fiscal_year=fiscal_year, basis=basis, available_at=available_at,
        source_id=result.snapshot.id, source_locator=locator, extraction_status="unverified",
    )
    if len(result.facts) >= MAX_FACTS:
        raise InsufficientEvidence("document exceeds the 250-fact extraction limit; narrow the selected pages or filing")
    result.facts.append(fact)
    result.excerpts[fid] = excerpt[:1500]


def _pdf_pages(body: bytes, pages: list[int] | None, basis: str | None = None) -> list[dict]:
    """Untrusted PDF parsing is isolated with fixed CPU, memory and wall bounds."""
    if pages is not None and (not isinstance(pages, list) or not 1 <= len(pages) <= 100
                             or any(type(p) is not int or p < 1 for p in pages) or len(set(pages)) != len(pages)):
        raise ValueError("pages must contain 1 to 100 distinct positive PDF page numbers")
    from quant_brain.core.pdf_process import run_pdf_worker, PDFWorkerFailure
    try:
        payload = run_pdf_worker(Path(__file__).with_name("filing_pdf_worker.py"), body,
                                 json.dumps({"pages": pages, "basis": basis}))
        response = json.loads(payload)
        if isinstance(response, dict) and response.get("error"):
            error = InsufficientEvidence("PDF extraction could not run: " + response["error"])
            error.code = response["error"]
            raise error
        if not isinstance(response, list):
            raise ValueError("invalid PDF worker response")
        return response
    except PDFWorkerFailure as exc:
        error = InsufficientEvidence("PDF extraction unavailable: " + exc.code)
        error.code = exc.code
        raise error from None
    except (ValueError, TypeError) as exc:
        raise InsufficientEvidence("PDF extraction returned invalid bounded output") from exc



def _derive_revenue(result: ParsedFiling, block: dict) -> None:
    """Only sum the complete, closed products/services/other-operating block.

    This is a calculation over source rows, never a claim that a total was printed.
    Unknown, duplicated, missing or dash components prevent a derived total.
    """
    if not block.get("closed") or not block.get("valid"):
        return
    grouped = {}
    for fact in block["facts"]:
        grouped.setdefault((fact.period_start, fact.period_end, fact.basis, fact.currency, fact.scale), []).append(fact)
    for key, inputs in grouped.items():
        if len(inputs) != 3 or {f.metric for f in inputs} != set(REVENUE_COMPONENTS.values()) or any(f.value is None for f in inputs):
            result.warnings.append("Revenue component block incomplete or ambiguous; no total derived")
            continue
        if any(f.metric == "revenue" and (f.period_start,f.period_end,f.basis,f.currency,f.scale)==key for f in result.facts):
            continue  # an explicit reported total takes precedence
        with localcontext() as context:
            context.prec = 80
            value = sum((f.value for f in inputs), Decimal(0))
        expression = " + ".join(str(f.value) for f in inputs) + " = " + str(value)
        template = inputs[0]
        locator = "derived:revenue_components_v1;inputs=" + ",".join(f.id for f in inputs)
        _add(result, metric="revenue", definition="derived revenue from operations (products + services + other operating revenue)",
             value=value, raw=str(value), scale=template.scale, currency=template.currency,
             start=template.period_start, end=template.period_end, basis=template.basis,
             locator=locator, excerpt="Derived total, not a printed source row: " + expression + "; " + " | ".join(result.excerpts[f.id] for f in inputs),
             available_at=template.available_at, fiscal=template.fiscal_convention, fiscal_year=template.fiscal_year)
        derived = result.facts[-1]
        result.derivations[derived.id] = {"rule_version": "revenue_components_v1", "operation": "sum",
                                        "input_fact_ids": [f.id for f in inputs], "expression": expression,
                                        "result": str(value), "unit": derived.raw_unit,
                                        "status": "calculated_from_unverified_source_rows"}
        result.warnings.append("Revenue from operations derived from three explicitly reported components; see derivations and input source locations")


def _indian_interim_page(result, page, lines, basis, currency, scale, available_at):
    """Read only aligned, explicitly grouped three/six/nine/twelve-month columns.

    Group names must be centered over their columns and dates must be complete.
    Unknown layouts yield no facts, rather than guessing a period from ordering.
    """
    period_re = re.compile(r"\b(quarter|half\s+year|three|six|nine|twelve|3|6|9|12|year)\s+(?:months?\s+(?:period\s+)?)?ended\b", re.I)
    periods = []
    for line in lines[:18]:
        if re.search(r"\bstatement\s+of\b", line, re.I) or re.match(r"^\s*(?:for|results for)\s+", line, re.I):
            continue
        for m in period_re.finditer(line):
            word = re.sub(r"\s+", " ", m[1].lower())
            if word not in ("quarter", "half year", "year") and not re.search(r"months?", m.group(), re.I):
                continue
            periods.append(((m.start()+m.end())/2, {"quarter":3,"half year":6,"three":3,"six":6,"nine":9,"twelve":12,"3":3,"6":6,"9":9,"12":12,"year":12}[word]))
    if not periods or len({x for x,_ in periods}) != len(periods):
        result.warnings.append(f"PDF page {page['page']}: interim period headings absent or ambiguous; skipped")
        return
    date_re = re.compile(r"(?:(\d{1,2})\s+("+_MONTH_RE+r"),?\s+(20\d{2})|("+_MONTH_RE+r")\s+(\d{1,2}),?\s+(20\d{2})|(\d{1,2})\.(\d{1,2})\.(20\d{2}))", re.I)
    date_lines = [(i, list(date_re.finditer(line))) for i,line in enumerate(lines[:18])]
    date_lines = [(i,ms) for i,ms in date_lines if len(ms)>=2]
    # Some issuer PDFs put month/day and year on two aligned physical rows.
    if not date_lines:
        short = re.compile(r"(?:(?:"+_MONTH_RE+r")\s+\d{1,2},?|\d{1,2}\s+(?:"+_MONTH_RE+r"))", re.I)
        for i in range(min(17,len(lines)-1)):
            parts=list(short.finditer(lines[i]))
            years=list(re.finditer(r"\b20\d{2}\b",lines[i+1]))
            if len(parts)<2 or len(parts)!=len(years):
                continue
            centers=[(m.start()+m.end())/2 for m in parts]
            width=min(b-a for a,b in zip(centers,centers[1:]))/2
            if not all(abs((y.start()+y.end())/2-c)<width for y,c in zip(years,centers)):
                continue
            # Build matches in a position-preserving virtual line.
            virtual=list(lines[i].ljust(max(len(lines[i]),len(lines[i+1]))+6))
            for part,year in zip(reversed(parts),reversed(years)):
                virtual[part.end():part.end()]=list(" "+year.group())
            matches=list(date_re.finditer("".join(virtual)))
            # Insertions shift later positions; retain real centers via wrappers.
            if len(matches)==len(parts):
                class PositionedDate:
                    def __init__(self, match, part): self.match,self.part=match,part
                    def __getitem__(self, key): return self.match[key]
                    def start(self): return self.part.start()
                    def end(self): return self.part.end()
                    def group(self): return self.match.group()
                date_lines.append((i+1,[PositionedDate(m,p) for m,p in zip(matches,parts)]))
    if len(date_lines) != 1:
        result.warnings.append(f"PDF page {page['page']}: interim date columns absent or ambiguous; skipped")
        return
    hi, matches = date_lines[0]
    centers=[(m.start()+m.end())/2 for m in matches]
    spacing=min(b-a for a,b in zip(centers,centers[1:]))
    if spacing < 8:
        result.warnings.append(f"PDF page {page['page']}: interim columns are too close; skipped")
        return
    radius=min(20,spacing/2)
    # Every period-like heading over the value columns must be one we recognise.
    # Otherwise a column such as "Year to date" would inherit a neighbouring
    # "3 months ended" heading and a nine-month total would be saved as a quarter.
    heading_end = hi - 1 if hasattr(matches[0], "part") else hi
    span = (centers[0]-radius, centers[-1]+radius)
    periodish = re.compile(r"\b(?:months?|quarters?|year|years|half|ytd|to\s+date|cumulative|period|three|six|nine|twelve|weeks?|days?)\b", re.I)
    for line in lines[:heading_end]:
        if re.search(r"\bstatement\s+of\b", line, re.I) or re.match(r"^\s*(?:for|results for)\s+", line, re.I):
            continue
        covered = [m.span() for m in period_re.finditer(line)]
        for word in periodish.finditer(line):
            if not (span[0] <= (word.start()+word.end())/2 <= span[1]):
                continue
            inside = any(a <= word.start() and word.end() <= b for a, b in covered)
            if not inside or re.fullmatch(r"ytd|to\s+date|cumulative", word.group(), re.I):
                result.warnings.append(f"PDF page {page['page']}: unrecognised interim period heading {word.group()!r}; skipped")
                return
    ordered=sorted(periods)
    # A heading denotes a whole adjacent group; its center must lie within that group.
    assignment=[]
    for center in centers:
        distances=[abs(center-x) for x,_ in ordered]
        if distances.count(min(distances)) != 1:
            result.warnings.append(f"PDF page {page['page']}: interim heading alignment ambiguous; skipped")
            return
        assignment.append(distances.index(min(distances)))
    if set(assignment) != set(range(len(ordered))):
        result.warnings.append(f"PDF page {page['page']}: interim heading coverage ambiguous; skipped")
        return
    for idx,(center,_) in enumerate(ordered):
        group=[centers[j] for j,a in enumerate(assignment) if a==idx]
        if abs(center - sum(group)/len(group)) > radius/2:
            result.warnings.append(f"PDF page {page['page']}: interim group not centered on its columns; skipped")
            return
    columns=[]
    for m,idx in zip(matches,assignment):
        try:
            if m[7]: end=date(int(m[9]),int(m[8]),int(m[7]))
            elif m[1]: end=date(int(m[3]),next(i+1 for i,x in enumerate(_MONTHS) if x.lower()==m[2].lower()),int(m[1]))
            else: end=date(int(m[6]),next(i+1 for i,x in enumerate(_MONTHS) if x.lower()==m[4].lower()),int(m[5]))
        except ValueError:
            result.warnings.append(f"PDF page {page['page']}: invalid interim date; skipped")
            return
        months=ordered[idx][1]
        # Supported Indian fiscal calendar is explicitly bounded to quarter-ends.
        if (end.month,end.day) not in {(3,31),(6,30),(9,30),(12,31)}:
            result.warnings.append(f"PDF page {page['page']}: unsupported interim period end; skipped")
            return
        if months != 3 and (end.month,end.day) != {6:(9,30),9:(12,31),12:(3,31)}[months]:
            result.warnings.append(f"PDF page {page['page']}: interim period is incompatible with the supported March fiscal year; skipped")
            return
        start_month=(end.month-months)%12+1
        start_year=end.year if start_month <= end.month else end.year-1
        columns.append((m,end,date(start_year,start_month,1),months))
    label_end=max(0,int(centers[0]-radius))
    for line_no,line in enumerate(lines[hi+1:],hi+2):
        label=re.sub(r"\s+", " ",line[:label_end].strip()).lower()
        label=re.sub(r"^(?:\(?[ivxlc]+\)?[.)]?|\(?[a-z]\)[.)]?|\d+[.)])\s+", "",label)
        label=re.sub(r"[ *†‡]+$", "",label)
        metric=PDF_METRICS.get(label)
        if metric is None or metric in INSTANT_METRICS:
            continue
        for (m,end,start,months),center in zip(columns,centers):
            values=[n for n in _NUMBER.finditer(line) if abs((n.start()+n.end())/2-center)<radius]
            if len(values)!=1:
                result.warnings.append(f"PDF page {page['page']} line {line_no}: ambiguous numeric column; skipped")
                continue
            raw=values[0].group()
            try: value = _cell_number(line, values[0], radius)
            except ValueError:
                result.warnings.append(f"PDF page {page['page']} line {line_no}: ambiguous numeric sign; skipped")
                continue
            _add(result,metric=metric,definition=label,value=value,raw=raw,scale=scale,currency=currency,
                 start=start,end=end,basis=basis,locator=f"pdf:page={page['page']};line={line_no};column={m.group()};column_pos={m.start()};months={months}",
                 excerpt=f"{months} months ended {end.isoformat()}; " + line.strip(),available_at=available_at,fiscal="annual_03_31",
                 fiscal_year=end.year if end.month==3 else end.year+1)


def _pdf(result: ParsedFiling, body: bytes, pages: list[int] | None, expected_name: str,
         available_at: datetime | None, requested_basis: str | None = None,
         currency_hint: str | None = None) -> None:
    extracted = _pdf_pages(body, pages) if requested_basis is None else _pdf_pages(body, pages, requested_basis)
    result.page_selection = extracted[0].get("page_selection", {}) if extracted else {}
    if result.page_selection.get("mode") == "automatic":
        result.warnings.append("Automatic primary statement discovery used " + str(result.page_selection["selected_pages"]) + "; basis policy: " + result.page_selection["basis_policy"])
    if not any(_key(expected_name) in _key(p["text"] + p.get("identity_text", "") + p.get("issuer_identity_text", "")) for p in extracted):
        raise InsufficientEvidence("requested company name was not found in the selected document pages")
    cover = re.sub(r"\s+", " ", extracted[0].get("identity_text", "")[:2000]) if extracted else ""
    cover_bases = set(re.findall(r"Report on the Audit of the (Standalone|Consolidated) Financial Statements", cover, re.I))
    for page in extracted:
        lines = page["text"].splitlines()
        if re.search(r'\b(?:restated|re-stated|unaudited|audited|limited review|balancing figure)\b', page['text'], re.I):
            result.warnings.append(f"PDF page {page['page']}: assurance, restatement or balancing labels may appear; column-level attribution is not established and requires source review")
        # Admit statement pages only; a note, narrative or highlights table is not a primary statement.
        heading = re.sub(r"\s+", " ", " ".join(lines[:8])).lower()
        from quant_brain.core.filing_pdf_worker import statement_titles
        company_prefix = re.compile(r"^" + re.escape(re.sub(r"\s+", " ", expected_name.strip())) + r"\s+", re.I)
        title_lines = [company_prefix.sub("", re.sub(r"\s+", " ", line.strip())) for line in lines[:8]]
        if not statement_titles(title_lines) or re.search(r"notes to (?:the )?(?:consolidated|standalone)?\s*financial statements", heading):
            continue
        bases = set(re.findall(r"\b(consolidated|standalone)\b", heading))
        if not bases and len(cover_bases) == 1:
            bases = {next(iter(cover_bases)).lower()}
            result.warnings.append(f"PDF page {page['page']}: reporting basis taken from the document's explicit audit-cover heading")
        if len(bases) != 1:
            result.warnings.append(f"PDF page {page['page']}: reporting basis absent or ambiguous; skipped")
            continue
        basis = bases.pop()
        if requested_basis and basis != requested_basis:
            continue
        header = " ".join(lines[:8])
        currencies = set(page["font_currencies"])
        if re.search(r"₹|\bINR\b|\brupees?\b", header, re.I): currencies.add("INR")
        if re.search(r"\bUSD\b|US\s*\$|\bdollars?\b", header, re.I): currencies.add("USD")
        scales = {s.lower().rstrip("s") for s in re.findall(r"\b(crores?|lakhs?|millions?|billions?|thousands?)\b", header, re.I)}
        if currency_hint and currencies and currencies != {currency_hint}:
            raise InsufficientEvidence(f"PDF page {page['page']}: caller-confirmed currency conflicts with source currency")
        if not currencies and currency_hint:
            currencies.add(currency_hint)
            result.warnings.append(f"PDF page {page['page']}: currency supplied by caller for a graphical or unreadable unit label; verify source page")
        if len(currencies) != 1 or len(scales) != 1:
            result.warnings.append(f"PDF page {page['page']}: currency or scale absent or ambiguous; skipped")
            continue
        currency, scale = currencies.pop(), scales.pop()
        if re.search(r"discontinued operations", page["text"], re.I):
            result.warnings.append("Statement distinguishes continuing and discontinued operations; total profit and cash conversion require review of that split; no recurring-profit adjustment was performed")
        if page["font_currencies"]:
            result.warnings.append(f"PDF page {page['page']}: INR identified from embedded rupee font")
        # Never let the annual path interpret an interim table as full-year data.
        if re.search(r"\b(?:(?:three|six|nine|twelve|\d+)\s+months?(?:\s+period)?|quarter|half\s+year|year.to.date|period)\s+ended\b", " ".join(lines[:18]), re.I):
            if result.market == "IN":
                _indian_interim_page(result, page, lines, basis, currency, scale, available_at)
            else:
                result.warnings.append(f"PDF page {page['page']}: US interim PDF durations are unsupported; skipped")
            continue
        # Headers may have a note column between "year ended" and the dates.
        # Keep physical column positions; month-first and day-first labels are explicit.
        instant = bool(re.search(r"balance sheets?", heading))
        date_pattern = (r"(?:(?P<day>\d{1,2})(?:st|nd|rd|th)?\s+(?P<month>"+_MONTH_RE+r"),?\s+(?P<year>20\d{2})"
                        r"|(?P<month2>"+_MONTH_RE+r")\s+(?P<day2>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<year2>20\d{2})"
                        r"|(?P<day3>\d{1,2})\.(?P<month3>\d{1,2})\.(?P<year3>20\d{2}))")
        def date_of(m):
            if m["year3"]: return date(int(m["year3"]),int(m["month3"]),int(m["day3"]))
            month_name=m["month"] or m["month2"]
            month=next(i+1 for i,n in enumerate(_MONTHS) if n.lower()==month_name.lower())
            return date(int(m["year"] or m["year2"]),month,int(m["day"] or m["day2"]))
        dates=list(re.finditer(date_pattern,header,re.I))
        if not dates or (not instant and not re.search(r"year\s+ended",header,re.I)):
            result.warnings.append(f"PDF page {page['page']}: supported annual/instant period heading absent; skipped")
            continue
        first_date=date_of(dates[0]); month,day=first_date.month,first_date.day
        pattern = date_pattern if instant else r"\b(20\d{2})[-–](\d{2})\b"
        headers = [(i,list(re.finditer(pattern,line,re.I))) for i,line in enumerate(lines[:18])]
        headers = [(i,ms) for i,ms in headers if len(ms)>=2 and (not instant or len({date_of(m) for m in ms})>=2)]
        full_dates=instant;year_only=False
        if not headers and not instant:
            headers=[(i,list(re.finditer(date_pattern,line,re.I))) for i,line in enumerate(lines[:18])]
            headers=[(i,ms) for i,ms in headers if len(ms)>=2 and len({date_of(m) for m in ms})>=2];full_dates=bool(headers)
        if not headers and not instant:
            headers=[(i,list(re.finditer(r"\b(20\d{2})\b",line))) for i,line in enumerate(lines[:18])]
            headers=[(i,ms) for i,ms in headers if len(ms) in {2,3,4}];year_only=True
        if not headers:
            result.warnings.append(f"PDF page {page['page']}: dated column positions absent; skipped")
            continue
        hi,matches=headers[0]
        groups=[matches] if len(matches)==3 else [matches[i:i+2] for i in range(0,len(matches),2)]
        previous_end = 0
        for columns in groups:
            if len(columns) < 2: continue
            if not full_dates and not year_only and any(int(m[1])+1 != int(m[1])//100*100+int(m[2]) for m in columns):
                continue
            centers = [(m.start()+m.end())/2 for m in columns]
            radius = min(20, min(b-a for a,b in zip(centers,centers[1:]))/2)
            label_start, label_end = previous_end, max(previous_end,int(centers[0]-radius))
            previous_end = int(centers[-1]+radius)
            block = {"started": False, "closed": False, "valid": True, "facts": []}
            for line_no,line in enumerate(lines[hi+1:],hi+2):
                label = re.sub(r"\s+", " ",line[label_start:label_end].strip()).lower()
                label = re.sub(r"[ *†‡]+$", "",label)
                label = re.sub(r"\s+\d+(?:\.\d+)?[a-z]?(?:\([ivx]+\))?(?:,\s*\d+[a-z]?)*$", "",label)
                label = re.sub(r"^(?:\(?[ivxlc]+\)?[.)]?|\(?[a-z]\)[.)]?|\d+[.)])\s+", "",label)
                label = re.sub(r"\s*\([a-z]+(?:[+–-][a-z]+)*\)\s*$", "",label)
                if label == "revenue from operations" and not instant:
                    block["started"] = True
                elif block["started"] and not block["closed"]:
                    if label == "other income" or label.startswith("total income"):
                        block["closed"] = True
                    elif label not in REVENUE_COMPONENTS and label:
                        block["valid"] = False
                metric = PDF_METRICS.get(label)
                component = block["started"] and not block["closed"] and label in REVENUE_COMPONENTS
                if component:
                    metric = REVENUE_COMPONENTS[label]
                kind, fact_scale = "monetary", scale
                eps = re.fullmatch(r"(basic|diluted)(?:\s*\(in\s+(?:c|₹|inr|rs\.?|rupees?)\))?",label)
                panel_context = " ".join(x[label_start:] for x in lines[max(0,line_no-12):line_no])
                if eps and re.search(r"earnings per (?:equity )?share",panel_context,re.I) and not re.search(r"weighted average (?:number|equity)|number of (?:equity )?shares",panel_context,re.I):
                    metric = "basic_eps" if eps[1] == "basic" else "diluted_eps"
                    kind, fact_scale = "per_share", "ones"
                if metric is None or (metric in INSTANT_METRICS) != instant:
                    continue
                candidates = list(_NUMBER.finditer(line))
                for col,center in zip(columns,centers):
                    values = [n for n in candidates if abs((n.start()+n.end())/2-center) < radius]
                    if len(values) != 1:
                        result.warnings.append(f"PDF page {page['page']} line {line_no}: ambiguous numeric column; skipped")
                        continue
                    if full_dates:
                        end = date_of(col)
                    else:
                        end = date(int(col[1]) if year_only else int(col[1])+1,month,day)
                    start = end if instant else date(end.year-1,month,day)+timedelta(days=1)
                    raw = values[0].group()
                    try: value = _cell_number(line, values[0], radius)
                    except ValueError:
                        result.warnings.append(f"PDF page {page['page']} line {line_no}: ambiguous numeric sign; skipped")
                        continue
                    _add(result,metric=metric,definition=label,value=value,raw=raw,
                         scale=fact_scale,currency=currency,start=start,end=end,basis=basis,
                         locator=f"pdf:page={page['page']};line={line_no};column={col.group()};position={col.start()}",
                         excerpt=line.strip(),available_at=available_at,
                         fiscal="annual_instant" if instant else f"annual_{month:02}_{day:02}",
                         period_type="instant" if instant else "duration",kind=kind,
                         fiscal_year=end.year if result.market=="IN" and (not instant or (month,day)==(3,31)) else None)
                    if component:
                        block["facts"].append(result.facts[-1])
            if block["started"]:
                _derive_revenue(result, block)
    if result.page_selection:
        result.page_selection["fact_pages"] = sorted({int(m[1]) for f in result.facts if (m := re.match(r"pdf:page=(\d+);", f.source_locator))})
    result.parser = "indian_interim_pdf_table" if any(";months=" in f.source_locator for f in result.facts) else "annual_pdf_table"


def _sec_json(result: ParsedFiling, body: bytes, accession: str | None) -> None:
    if not accession or not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession):
        raise InsufficientEvidence("SEC companyfacts JSON requires one explicit accession (##########-##-######); choose original or amended filing explicitly")
    obj = json.loads(body, parse_float=Decimal, object_pairs_hook=_json_pairs)
    cik = f"{int(obj['cik']):010}"
    if result.entity_id != f"US:{cik}":
        raise InsufficientEvidence("SEC CIK does not match the requested entity_id (use US:##########)")
    if _key(result.entity_name) != _key(obj.get("entityName", "")):
        raise InsufficientEvidence("SEC company name does not match the requested entity_name")
    accepted_dates = set()
    annual_ends = set()
    annual_records=[]
    for tag,concept in obj.get("facts", {}).get("us-gaap", {}).items():
        if METRICS.get(tag.lower()) is None or METRICS.get(tag.lower()) in INSTANT_METRICS: continue
        for records in concept.get("units", {}).values():
            for r in records:
                if r.get("accn") == accession and r.get("form") in {"10-K","10-K/A","10-Q","10-Q/A"} and r.get("start"):
                    start,end = date.fromisoformat(r["start"]),date.fromisoformat(r["end"])
                    if 89 <= (end-start).days+1 <= 371:
                        annual_ends.add(end);annual_records.append(r)
    weekly_calendar = any((date.fromisoformat(r["end"])-date.fromisoformat(r["start"])).days+1 in {364,371} for r in annual_records)
    report_end=max(annual_ends) if annual_ends else None
    focuses={r.get("fy") for r in annual_records if date.fromisoformat(r["end"])==report_end and type(r.get("fy")) is int}
    report_year=next(iter(focuses)) if len(focuses)==1 else None
    def fiscal_label(end):
        if report_year is None or report_end is None: return None
        days=(report_end-end).days
        years=(days+183)//365
        if years<0 or abs(days-years*365)>max(14,years*2): return None
        return report_year-years
    for tag,concept in obj.get("facts",{}).get("us-gaap",{}).items():
        metric = METRICS.get(tag.lower())
        if metric is None: continue
        instant = metric in INSTANT_METRICS
        kind = "per_share" if metric in PER_SHARE_METRICS else "monetary"
        for unit,records in concept.get("units",{}).items():
            if kind == "per_share":
                if unit not in {"USD/shares","INR/shares"}: continue
                currency = unit.split("/")[0]
            else:
                if unit not in {"USD","INR"}: continue
                currency = unit
            for index,record in enumerate(records):
                if record.get("accn") != accession or record.get("form") not in {"10-K","10-K/A","10-Q","10-Q/A"}: continue
                end = date.fromisoformat(record["end"])
                if instant:
                    if record.get("start") or end not in annual_ends: continue
                    start,days = end,1
                else:
                    if not record.get("start"): continue
                    start = date.fromisoformat(record["start"])
                    days = (end-start).days+1
                    if not (89 <= days <= 280 or days in {364,365,366,371}): continue
                filed = date.fromisoformat(record["filed"])
                available = datetime.combine(filed+timedelta(days=1),time(),ZoneInfo("America/New_York")).astimezone(timezone.utc)
                accepted_dates.add(available)
                raw = str(record["val"])
                escaped_unit = unit.replace("~","~0").replace("/","~1")
                _add(result,metric=metric,definition=f"us-gaap:{tag}",value=Decimal(raw),raw=raw,
                     scale="ones",currency=currency,start=start,end=end,basis="consolidated",
                     locator=f"json:/facts/us-gaap/{tag}/units/{escaped_unit}/{index};accession={accession}",
                     excerpt=json.dumps(record,default=str,sort_keys=True),available_at=available,
                     fiscal="annual_instant" if instant else "52_53_week" if days in {364,371} or (weekly_calendar and days in {91,98}) else "unspecified_fiscal_calendar",
                     period_type="instant" if instant else "duration",kind=kind,fiscal_year=fiscal_label(end))
    if len(accepted_dates)>1:
        raise InsufficientEvidence("SEC accession contains inconsistent filed dates; source availability is ambiguous")
    if accepted_dates:
        result.snapshot = result.snapshot.model_copy(update={"published_at": max(accepted_dates), "document_id": accession})
    result.warnings.append("SEC availability uses the next midnight Eastern after filed date; intraday availability is not established")
    result.parser = "sec_companyfacts_accession"


@dataclass
class _Node:
    tag: str
    attrs: dict
    children: list = field(default_factory=list)
    text: list = field(default_factory=list)

    def all(self):
        yield self
        for c in self.children: yield from c.all()

    def content(self):
        return "".join(item.content() if isinstance(item, _Node) else item for item in self.text)


class _Inline(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {})
        self.stack = [self.root]
        self.count = 0

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if self.count > 100000: raise ValueError("HTML node limit exceeded")
        node = _Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        self.stack[-1].text.append(node)
        if tag not in {"br","hr","img","meta","link","input","wbr","area","base","col","embed","param","source"}:
            self.stack.append(node)
        if len(self.stack) > 100: raise ValueError("HTML nesting limit exceeded")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].text.append(data)


def _inline(result: ParsedFiling, body: bytes, available_at: datetime | None) -> None:
    raw = body.decode("utf-8-sig", errors="strict")
    if re.search(r"<!\s*(?:ENTITY|DOCTYPE)\b[^>]*\b(?:SYSTEM|PUBLIC)\b", raw, re.I):
        raise ValueError("external document declarations are unsupported")
    tree = _Inline(); tree.feed(raw)
    nodes = list(tree.root.all())
    contexts, units = {}, {}
    for node in nodes:
        local = node.tag.split(":")[-1]
        if local == "context":
            children = list(node.all())
            if any(c.tag.split(":")[-1] in {"segment","scenario","explicitmember","typedmember"} for c in children): continue
            vals = {c.tag.split(":")[-1]:c.content().strip() for c in children}
            if "identifier" not in vals or not ("instant" in vals or {"startdate","enddate"} <= vals.keys()): continue
            if not vals["identifier"].isdigit(): continue
            if result.entity_id != f"US:{int(vals['identifier']):010}":
                raise InsufficientEvidence("inline XBRL entity identifier does not match requested US CIK")
            contexts[node.attrs.get("id")] = (date.fromisoformat(vals.get("instant",vals.get("startdate"))), date.fromisoformat(vals.get("instant",vals.get("enddate"))), "instant" if "instant" in vals else "duration")
        elif local == "unit":
            measures = [c.content().strip().split(":")[-1].upper() for c in node.all() if c.tag.split(":")[-1] == "measure"]
            if len(measures)==1 and measures[0] in {"USD","INR"}:
                units[node.attrs.get("id")] = (measures[0],"monetary")
            numerator = [c for c in node.all() if c.tag.split(":")[-1]=="unitnumerator"]
            denominator = [c for c in node.all() if c.tag.split(":")[-1]=="unitdenominator"]
            if len(numerator)==len(denominator)==1:
                nm = [c.content().strip().split(":")[-1].upper() for c in numerator[0].all() if c.tag.split(":")[-1]=="measure"]
                dm = [c.content().strip().split(":")[-1].upper() for c in denominator[0].all() if c.tag.split(":")[-1]=="measure"]
                if len(nm)==1 and nm[0] in {"USD","INR"} and dm==["SHARES"]:
                    units[node.attrs.get("id")] = (nm[0],"per_share")
    names = {n.content().strip() for n in nodes if n.attrs.get("name", "").lower()=="dei:entityregistrantname"}
    if len(names)!=1 or _key(next(iter(names))) != _key(result.entity_name):
        raise InsufficientEvidence("inline XBRL registrant name absent or mismatched")
    focuses={int(n.content().strip()) for n in nodes if n.attrs.get("name","").lower()=="dei:documentfiscalyearfocus" and re.fullmatch(r"20[0-9]{2}",n.content().strip())}
    report_year=next(iter(focuses)) if len(focuses)==1 else None
    annual_ends={contexts[n.attrs.get("contextref")][1] for n in nodes
                 if n.tag=="ix:nonfraction" and n.attrs.get("name","").lower().startswith("us-gaap:")
                 and METRICS.get(n.attrs["name"].split(":")[-1].lower()) is not None
                 and METRICS.get(n.attrs["name"].split(":")[-1].lower()) not in INSTANT_METRICS
                 and n.attrs.get("contextref") in contexts
                 and contexts[n.attrs["contextref"]][2]=="duration"
                 and 89 <= (contexts[n.attrs["contextref"]][1]-contexts[n.attrs["contextref"]][0]).days+1 <= 371}
    weekly_calendar = any(n.attrs.get("contextref") in contexts and
                          (contexts[n.attrs["contextref"]][1]-contexts[n.attrs["contextref"]][0]).days+1 in {364,371}
                          for n in nodes if n.tag == "ix:nonfraction" and n.attrs.get("name", "").lower().startswith("us-gaap:"))
    report_end=max(annual_ends) if annual_ends else None
    def fiscal_label(end):
        if report_year is None or report_end is None: return None
        days=(report_end-end).days;years=(days+183)//365
        if years<0 or abs(days-years*365)>max(14,years*2): return None
        return report_year-years
    for index, node in enumerate(nodes):
        if node.tag != "ix:nonfraction": continue
        name = node.attrs.get("name", "")
        if not name.lower().startswith("us-gaap:"): continue
        metric = METRICS.get(name.split(":")[-1].lower())
        period, unit = contexts.get(node.attrs.get("contextref")), units.get(node.attrs.get("unitref"))
        if not metric or not period or not unit: continue
        currency,kind = unit
        if (metric in PER_SHARE_METRICS) != (kind=="per_share"): continue
        if (metric in INSTANT_METRICS) != (period[2]=="instant"): continue
        days = (period[1]-period[0]).days+1
        if period[2]=="duration" and not (89 <= days <= 280 or days in {364,365,366,371}): continue
        if node.attrs.get("format", "").split(":")[-1].lower() not in {"", "num-dot-decimal", "numdotdecimal"}:
            result.warnings.append("Unsupported XBRL numeric transform skipped"); continue
        scale = {"0":"ones","3":"thousand","5":"lakh","6":"million","7":"crore","9":"billion"}.get(node.attrs.get("scale","0"))
        if not scale or (kind=="per_share" and scale!="ones") or node.attrs.get("continuedat") or node.attrs.get("xsi:nil") in {"true","1"}: continue
        text = node.content().strip().replace("\u00a0", "")
        if not re.fullmatch(r"\(?[-−]?[0-9][0-9,]*(?:\.[0-9]+)?\)?", text): continue
        value = _number(text)
        if node.attrs.get("sign")=="-": value=-abs(value)
        raw_value = str(value) if value<0 and not text.startswith(("-","−","(")) else text
        _add(result,metric=metric,definition=name,value=value,raw=raw_value,scale=scale,currency=currency,
             start=period[0],end=period[1],basis="consolidated",locator=f"html:node={index};context={node.attrs.get('contextref')};concept={name}",
             excerpt=f"{name}; context={node.attrs.get('contextref')}; scale={node.attrs.get('scale','0')}; sign={node.attrs.get('sign','+')}; text={text}",
             available_at=available_at,fiscal="annual_instant" if period[2]=="instant" else "52_53_week" if days in {364,371} or (weekly_calendar and days in {91,98}) else "unspecified_fiscal_calendar",
             period_type=period[2],kind=kind,fiscal_year=fiscal_label(period[1]))
    result.parser="sec_inline_xbrl"


def _india_xbrl(result: ParsedFiling, body: bytes, available_at: datetime | None, basis: str | None):
    """NSE/BSE 2020 Ind-AS instance facts with agreeing, unsegmented contexts."""
    import io
    import xml.etree.ElementTree as ET
    x = 'http://www.xbrl.org/2003/instance'
    fin_legacy = 'http://www.bseindia.com/xbrl/fin/2020-03-31/in-bse-fin'
    fin_integrated = 'http://www.sebi.gov.in/xbrl/2026-01-31/in-capmkt'
    iso = 'http://www.xbrl.org/2003/iso4217'
    try:
        body.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('Indian XBRL must use UTF-8 encoding') from exc
    if b'\x00' in body or b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        raise ValueError('XML declarations with entities or DTDs are unsupported')
    namespaces = {}
    try:
        elements = 0
        for event, pair in ET.iterparse(io.BytesIO(body), events=('start-ns','start')):
            if event=='start':
                elements += 1
                if elements>20000: raise ValueError('Indian XBRL element limit exceeded')
                continue
            prefix, namespace = pair
            if prefix in namespaces and namespaces[prefix] != namespace:
                raise ValueError('namespace prefix rebinding is unsupported')
            namespaces[prefix] = namespace
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ValueError('invalid XBRL XML') from exc
    if root.tag != f'{{{x}}}xbrl' or len(list(root.iter())) > 20000:
        raise InsufficientEvidence('unsupported or oversized Indian XBRL instance')
    available_taxonomies = set(namespaces.values()) & {fin_legacy, fin_integrated}
    if len(available_taxonomies) != 1:
        raise InsufficientEvidence('unsupported or ambiguous Indian XBRL taxonomy')
    fin = available_taxonomies.pop()
    contexts, units = {}, {}
    for node in root:
        if node.tag == f'{{{x}}}context':
            key = node.get('id')
            if not key or key in contexts: raise ValueError('duplicate XBRL context')
            contexts[key] = node
        elif node.tag == f'{{{x}}}unit':
            key = node.get('id')
            if not key or key in units: raise ValueError('duplicate XBRL unit')
            units[key] = node
    def qname(text):
        if not text or ':' not in text: return None
        prefix, local = text.strip().split(':', 1)
        return (namespaces.get(prefix), local)
    def measures(unit):
        return [qname(n.text) for n in unit.findall(f'.//{{{x}}}measure')]
    def currency_unit(ref, per_share):
        unit = units.get(ref)
        if unit is None: return False
        if not per_share:
            return len(unit) == 1 and unit[0].tag == f'{{{x}}}measure' and measures(unit) == [(iso, 'INR')]
        divide = unit.find(f'{{{x}}}divide')
        if len(unit) != 1 or divide is None or len(divide) != 2: return False
        num, den = divide.find(f'{{{x}}}unitNumerator'), divide.find(f'{{{x}}}unitDenominator')
        return num is not None and den is not None and measures(num) == [(iso, 'INR')] and measures(den) == [(x, 'shares')]
    def metadata(name, context=None):
        return [n.text.strip() for n in root if n.tag == f'{{{fin}}}{name}' and n.text and (context is None or n.get('contextRef') == context)]
    names = metadata('NameOfTheCompany')
    if not names or any(_key(n) != _key(result.entity_name) for n in names):
        raise InsufficientEvidence('XBRL issuer name does not match requested entity')
    if fin == fin_integrated:
        symbols, codes = metadata('Symbol'), metadata('ScripCode')
        if not symbols or any(symbol != result.entity_id[3:] for symbol in symbols) or not codes or len(set(codes)) != 1 or not re.fullmatch(r'[0-9]{1,12}', codes[0]):
            raise InsufficientEvidence('integrated XBRL symbol or scrip code does not match requested entity')
        for node in root:
            if node.tag in (f'{{{fin}}}Symbol', f'{{{fin}}}ScripCode', f'{{{fin}}}NameOfTheCompany'):
                ctx = contexts.get(node.get('contextRef'))
                identifier = ctx.find(f'{{{x}}}entity/{{{x}}}identifier') if ctx is not None else None
                if (identifier is None or identifier.get('scheme') != 'http://www.sebi.gov.in/in-capmkt/ScripCode'
                    or (identifier.text or '').strip() != codes[0] or ctx.find(f'.//{{{x}}}scenario') is not None
                    or ctx.find(f'.//{{{x}}}segment') is not None):
                    raise InsufficientEvidence('integrated XBRL identity metadata has an ambiguous context')
    mapping = {'RevenueFromOperations': ('revenue', 'monetary'),
               'ProfitLossForPeriod': ('net_income', 'monetary'),
               'BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations': ('basic_eps', 'per_share'),
               'DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations': ('diluted_eps', 'per_share')}
    skipped = False
    seen = set()
    for node in root:
        if not node.tag.startswith(f'{{{fin}}}'): continue
        concept = node.tag.split('}', 1)[1]
        if concept not in mapping: continue
        context_id = node.get('contextRef')
        context = contexts.get(context_id)
        if context is None: raise ValueError('XBRL fact has unknown context')
        entity = context.find(f'{{{x}}}entity')
        ident = entity.find(f'{{{x}}}identifier') if entity is not None else None
        expected_scheme = 'http://www.sebi.gov.in/in-capmkt/ScripCode' if fin == fin_integrated else 'http://www.nseindia.com/NSESymbol'
        expected_identifier = codes[0] if fin == fin_integrated else result.entity_id[3:]
        if ident is None or ident.get('scheme') != expected_scheme or (ident.text or '').strip() != expected_identifier:
            raise InsufficientEvidence('XBRL context issuer identifier does not match requested entity')
        if context.find(f'.//{{{x}}}segment') is not None or context.find(f'.//{{{x}}}scenario') is not None:
            skipped = True; continue
        period = context.find(f'{{{x}}}period')
        try:
            start = date.fromisoformat(period.findtext(f'{{{x}}}startDate'))
            end = date.fromisoformat(period.findtext(f'{{{x}}}endDate'))
        except (AttributeError, TypeError, ValueError):
            skipped = True; continue
        starts, ends = metadata('DateOfStartOfReportingPeriod', context_id), metadata('DateOfEndOfReportingPeriod', context_id)
        bases = metadata('NatureOfReportStandaloneConsolidated', context_id)
        if starts != [start.isoformat()] or ends != [end.isoformat()] or len(bases) != 1 or bases[0].lower() not in ('standalone', 'consolidated'):
            skipped = True; continue
        fact_basis = bases[0].lower()
        if basis and basis != fact_basis: continue
        metric, kind = mapping[concept]
        if not currency_unit(node.get('unitRef'), kind == 'per_share'):
            skipped = True; continue
        raw = (node.text or '').strip()
        if len(raw) > 128 or not re.fullmatch(r'-?\d+(?:\.\d+)?', raw):
            skipped = True; continue
        days = (end - start).days + 1
        if not (89 <= days <= 92 or 175 <= days <= 280 or days in (365, 366)):
            skipped = True; continue
        signature = (metric, context_id)
        if signature in seen: raise InsufficientEvidence('duplicate Indian XBRL fact in one context')
        seen.add(signature)
        _add(result, metric=metric, definition=f'Ind-AS {concept}', value=Decimal(raw), raw=raw, scale='ones', currency='INR',
             start=start, end=end, basis=fact_basis, locator=f'xbrl:{concept};context={context_id};unit={node.get("unitRef")}',
             excerpt=f'{concept}; context={context_id}; value={raw}; unit={node.get("unitRef")}', available_at=available_at,
             fiscal='reported_period', kind=kind)
    if skipped: result.warnings.append('Some Indian XBRL facts were skipped because context, period, basis, unit or dimensions were ambiguous')
    result.parser = 'india_indas_xbrl'


class _NSEResultsTables(HTMLParser):
    """Collect (section heading, row cells) from NSE's rendered integrated-filing page.

    Text is gathered in lists (linear time) and bounded, so a crafted page cannot
    make parsing quadratic or unbounded.
    """

    MAX_ROWS = 5000
    MAX_CELL_CHARS = 20000

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[str, list[str]]] = []
        self.section = ""
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._cell_len = 0
        self._heading: list[str] | None = None
        self._skip = 0

    def _text(self, parts):
        return " ".join("".join(parts).split())

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("h1", "h2", "h3", "h4"):
            self._heading = []
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell, self._cell_len = [], 0

    def handle_endtag(self, tag):
        if len(self.rows) >= self.MAX_ROWS:
            raise InsufficientEvidence("NSE results page has too many table rows")
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("h1", "h2", "h3", "h4") and self._heading is not None:
            text = self._text(self._heading)
            if text and not text.lower().startswith("amount in"):
                self.section = text
            self.rows.append((self.section, ["#heading", text]))
            self._heading = None
        elif tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(self._text(self._cell))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            cells = [c for c in self._row if c]
            if cells:
                self.rows.append((self.section, cells))
            self._row = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._cell is not None:
            self._cell_len += len(data)
            if self._cell_len > self.MAX_CELL_CHARS:
                raise InsufficientEvidence("NSE results page has an oversized table cell")
            self._cell.append(data)
        if self._heading is not None and sum(map(len, self._heading)) < self.MAX_CELL_CHARS:
            self._heading.append(data)


_NSE_PAGE_SCALES = {"actual": "ones", "actuals": "ones", "ones": "ones", "thousand": "thousand", "thousands": "thousand",
                    "lakh": "lakh", "lakhs": "lakh", "million": "million", "millions": "million",
                    "crore": "crore", "crores": "crore", "billion": "billion", "billions": "billion"}
_NSE_PAGE_METRICS = {
    "revenue from operations": ("revenue", "RevenueFromOperations", "monetary"),
    "total profit (loss) for period": ("net_income", "ProfitLossForPeriod", "monetary"),
    "basic earnings (loss) per share from continuing and discontinued operations":
        ("basic_eps", "BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "per_share"),
    "diluted earnings (loss) per share from continuing and discontinued operations":
        ("diluted_eps", "DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations", "per_share"),
}


def _nse_page_date(text: str) -> date:
    for fmt in ("%d-%m-%Y", "%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            continue
    raise InsufficientEvidence(f"unrecognised reporting date {text!r} on NSE results page")


def _nse_page_number(text: str) -> tuple[Decimal, str]:
    raw = text.strip()
    m = re.fullmatch(r"(\()?(-)?([0-9][0-9,]*(?:\.[0-9]+)?)(\))?", raw)
    if not m or bool(m.group(1)) != bool(m.group(4)) or (m.group(1) and m.group(2)):
        raise InsufficientEvidence(f"ambiguous numeric value {raw!r} on NSE results page")
    value = Decimal(m.group(3).replace(",", ""))
    return (-value if m.group(1) or m.group(2) else value), raw


def _nse_results_page(result: ParsedFiling, body: bytes, available_at: datetime | None, basis: str | None):
    """NSE's rendered Integrated Filing (Ind AS) results page, one fixed template for every issuer."""
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("NSE results page must use UTF-8 encoding") from exc
    tables = _NSEResultsTables()
    tables.feed(text)
    info: dict[str, list[str]] = {}
    for section, cells in tables.rows:
        if section == "General information about company" and len(cells) >= 2:
            info.setdefault(cells[0].lower(), []).append(cells[1])

    def single(label):
        values = info.get(label, [])
        return values[0] if len(set(values)) == 1 else None

    name, symbol = single("name of company"), single("nse symbol")
    if not name or _key(name) != _key(result.entity_name):
        raise InsufficientEvidence("NSE results page issuer name does not match requested entity")
    if not symbol or symbol != result.entity_id[3:]:
        raise InsufficientEvidence("NSE results page symbol does not match requested entity")
    currency = (single("description of presentation currency") or "").strip()
    if not re.fullmatch(r"INR(?: \(in Actuals?\))?", currency):
        raise InsufficientEvidence("NSE results page presentation currency is not explicitly INR")
    page_basis = (single("nature of report standalone or consolidated") or "").lower()
    if page_basis not in ("standalone", "consolidated"):
        raise InsufficientEvidence("NSE results page does not state standalone or consolidated basis")
    if basis and basis != page_basis:
        raise InsufficientEvidence(f"NSE results page is {page_basis}, not the requested {basis} basis")

    rows = [cells for section, cells in tables.rows if section == "Financial Results Ind-AS"]
    if not rows:
        raise InsufficientEvidence("NSE results page has no Ind-AS financial results table")
    headings = [c[1] for c in rows if c[0] == "#heading" and c[1].lower().startswith("amount in")]
    scales = set()
    for heading in headings:
        m = re.fullmatch(r"amount in \(([a-z]+)\)", heading.lower())
        if not m or m.group(1) not in _NSE_PAGE_SCALES:
            raise InsufficientEvidence(f"unrecognised amount unit {heading!r} on NSE results page")
        scales.add(_NSE_PAGE_SCALES[m.group(1)])
    rounding = (single("level of rounding used in financial results") or "").lower()
    if rounding:
        if rounding not in _NSE_PAGE_SCALES:
            raise InsufficientEvidence(f"unrecognised rounding {rounding!r} on NSE results page")
        scales.add(_NSE_PAGE_SCALES[rounding])
    if "actual" in currency.lower():
        scales.add("ones")
    if len(scales) != 1:
        raise InsufficientEvidence("NSE results page amount unit is missing or conflicting")
    scale = scales.pop()

    def labelled(label):
        return [c for c in rows if c[0] != "#heading" and any(x.lower() == label for x in c[:2])]

    def column_values(label):
        found = labelled(label)
        if len(found) != 1:
            raise InsufficientEvidence(f"NSE results page has {len(found)} '{label}' rows")
        cells = found[0]
        return cells[cells.index(next(x for x in cells[:2] if x.lower() == label)) + 1:]

    starts = [_nse_page_date(v) for v in column_values("date of start of reporting period")]
    ends = [_nse_page_date(v) for v in column_values("date of end of reporting period")]
    bases = [v.lower() for v in column_values("nature of report standalone or consolidated")]
    if not starts or len(starts) != len(ends) or len(bases) != len(starts) or set(bases) != {page_basis}:
        raise InsufficientEvidence("NSE results page reporting periods or basis columns are inconsistent")
    columns = []
    for index, (start, end) in enumerate(zip(starts, ends)):
        days = (end - start).days + 1
        if not (89 <= days <= 92 or 175 <= days <= 280 or days in (365, 366)):
            raise InsufficientEvidence(f"unsupported reporting period {start}..{end} on NSE results page")
        if (start, end) not in [c[1:] for c in columns]:
            columns.append((index, start, end))

    skipped = []
    for label, (metric, concept, kind) in _NSE_PAGE_METRICS.items():
        found = labelled(label)
        if not found:
            skipped.append(metric); continue
        if len(found) > 1 and len({tuple(f) for f in found}) > 1:
            raise InsufficientEvidence(f"conflicting '{label}' rows on NSE results page")
        values = column_values(label) if len(found) == 1 else found[0][found[0].index(next(x for x in found[0][:2] if x.lower() == label)) + 1:]
        if len(values) != len(starts):
            skipped.append(metric); continue
        for index, start, end in columns:
            value, raw = _nse_page_number(values[index])
            fact_scale = "ones" if kind == "per_share" else scale
            _add(result, metric=metric, definition=f"Ind-AS {concept}", value=value, raw=raw, scale=fact_scale,
                 currency="INR", start=start, end=end, basis=page_basis,
                 locator=f"html:Financial Results Ind-AS;row={label};column={index + 1}",
                 excerpt=f"{label}: {raw} ({'per share' if kind == 'per_share' else scale}); {start}..{end}; {page_basis}",
                 available_at=available_at, fiscal="reported_period", kind=kind)
    if skipped:
        result.warnings.append("NSE results page left these metrics blank or incomplete, so they were not extracted: " + ", ".join(sorted(set(skipped))))
    result.parser = "nse_results_page"


def parse_filing(body: bytes, *, market: str, entity_id: str, entity_name: str,
                 source_url: str | None = None, available_at: str | datetime | None = None,
                 accession: str | None = None, pages: list[int] | None = None,
                 retrieved_at: datetime | None = None, source_kind: str = "uploaded_filing",
                 basis: str | None = None, currency_hint: str | None = None,
                 _processing: dict | None = None, _identity_inferred: bool = False) -> ParsedFiling:
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BYTES:
        raise ValueError("document must contain between 1 byte and 40 MiB")
    if not body.startswith(b"%PDF-") and len(body) > MAX_TEXT_BYTES:
        raise ValueError("HTML and JSON documents must not exceed 20 MiB")
    if basis not in {None, "consolidated", "standalone"}: raise ValueError("unsupported reporting basis")
    if currency_hint not in {None, "INR", "USD"}: raise ValueError("currency_hint must be INR or USD")
    sniffed = body.removeprefix(b"\xef\xbb\xbf").lstrip()
    if currency_hint and not body.startswith(b"%PDF-") and not (market == "IN" and sniffed.startswith(b"<?xml")):
        raise ValueError("currency_hint is supported only for PDF or Indian XBRL filings")
    if market == "IN" and not body.startswith(b"%PDF-") and currency_hint not in (None, "INR"):
        raise ValueError("Indian XBRL currency hint conflicts with supported INR units")
    if market not in {"IN", "US"}: raise ValueError("market must be IN or US")
    if source_kind not in {"uploaded_filing", "official_https_download"}:
        raise ValueError("unsupported source acquisition kind")
    if not re.fullmatch(r"(?:IN:[A-Z0-9._&-]{1,80}|US:[0-9]{10})", entity_id):
        raise ValueError("entity_id must be IN:<issuer identifier> or US:<10-digit CIK>")
    if not entity_id.startswith(market+":"): raise ValueError("entity_id does not match market")
    if not isinstance(entity_name,str) or not 3<=len(entity_name)<=200: raise ValueError("entity_name must contain 3 to 200 characters")
    if source_url:
        from urllib.parse import urlsplit
        u=urlsplit(source_url)
        if u.scheme!="https" or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError("source_url must be public HTTPS without credentials, query or fragment")
    available=timestamp(available_at)
    digest=hashlib.sha256(body).hexdigest()
    identity_fields=[digest,source_url,available.isoformat() if available else None,accession,source_kind,
                     {'parser_version':PARSER_VERSION,'market':market,'pages':pages,
                      'basis':basis,'identity_inferred':_identity_inferred}]
    if currency_hint is not None: identity_fields.append({"currency_hint":currency_hint})
    rights="Source access is not a redistribution or commercial-data license"
    rights+='; extraction provenance: issuer_identity='+('document_inferred_not_registry_verified' if _identity_inferred else 'caller_supplied_not_registry_verified')
    if currency_hint: rights+='; currency_hint='+currency_hint+' (caller assertion; not independent verification)'
    if basis: rights+='; reporting_basis_requested='+basis+' (checked against supported source contexts)'
    if _processing is not None:
        fields=('original_sha256','derived_sha256','original_archive_id','derived_archive_id','processing_id')
        if not isinstance(_processing,dict) or any(not re.fullmatch(r'[a-f0-9]{64}',str(_processing.get(k,''))) for k in fields):
            raise ValueError('invalid preprocessing source linkage')
        if _processing['derived_sha256']!=digest: raise ValueError('derived source content mismatch')
        identity_fields.append({k:_processing[k] for k in fields})
        rights+='; rewritten PDF; original_sha256='+_processing['original_sha256']+'; original_archive_id='+_processing['original_archive_id']+'; processing_id='+_processing['processing_id']+'; review asserted by caller, not independently attested'
    source_identity=hashlib.sha256(json.dumps(identity_fields).encode()).hexdigest()
    snapshot=SourceSnapshot(id="source-"+source_identity,provider=source_kind,url=source_url,
        retrieved_at=retrieved_at or datetime.now(timezone.utc),published_at=available,content_hash=digest,
        document_id=accession,rights_policy=rights)
    out=ParsedFiling(snapshot,market,entity_id,entity_name)
    out.warnings.append("Machine extraction is source-bound, not independently audited; facts remain unverified")
    if market == "IN": out.warnings.append("Indian issuer identity inferred from document; not independently resolved to an exchange ticker" if _identity_inferred else "Indian issuer identifier supplied by caller; company name checked in document, ticker mapping not independently resolved")
    if available: out.warnings.append("Document availability supplied by caller; not independently verified")
    if body.startswith(b"%PDF-"):
        _pdf(out,body,pages,entity_name,available,basis,currency_hint)
    elif sniffed.startswith(b"{"):
        if market!="US": raise ValueError("SEC companyfacts JSON is supported for US entities")
        _sec_json(out,body,accession)
    elif market == "IN" and (sniffed.startswith(b"<?xml") or sniffed.startswith(b"<xbrli:xbrl")):
        _india_xbrl(out,body,available,basis)
    elif market == "IN" and sniffed[:200].lower().startswith((b"<!doctype html", b"<html")) and b"Integrated Filing" in body and b"General information about company" in body and b"Financial Results Ind-AS" in body:
        _nse_results_page(out,body,available,basis)
    else:
        if market!="US": raise InsufficientEvidence("Indian filings require a supported statement PDF or Ind-AS XBRL")
        _inline(out,body,available)
    if market == "IN" and any(f.metric == "net_income" for f in out.facts):
        out.warnings.append("Indian reported period profit may include non-controlling interests; review attribution before comparing it with parent-attributable net income")
    if not out.facts:
        details = "; ".join(out.warnings[-3:])
        raise InsufficientEvidence("no supported source-bound duration/instant/per-share facts found; scanned PDFs, ambiguous tables and custom tags are not guessed" + ("; " + details if details else ""))
    out.warnings=list(dict.fromkeys(out.warnings))
    # Preserve portable extraction assumptions on the source snapshot, so reads
    # of saved facts do not discard the original import's qualifications.
    notes=[w[:180] for w in out.warnings if any(k in w.lower() for k in ('currency supplied','basis inferred','assurance','restat','attribution','non-controlling'))][:5]
    if notes:
        out.snapshot=out.snapshot.model_copy(update={'rights_policy':(out.snapshot.rights_policy+'; extraction_notes='+json.dumps(notes,ensure_ascii=True))[:1950]})
    return out
