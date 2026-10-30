"""Bounded English financial-question planning over document metadata and typed facts.

No LLM, document instructions, arbitrary code, valuations or invented facts. The
returned selectors are visible in the evidence pack and use the normal guards.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from quant_brain.core.financial_facts import InsufficientEvidence

ALIASES = {
    "revenue": ["revenue from operations", "total net sales", "net sales", "revenues", "revenue"],
    "net_income": ["profit for the year", "net income", "net profit"],
    "profit_after_tax": ["profit after tax", "pat"],
    "operating_income": ["operating income", "operating profit"],
    "total_assets": ["total assets", "assets"],
    "total_liabilities": ["total liabilities", "liabilities"],
    "stockholders_equity": ["stockholders equity", "shareholders equity", "total equity"],
    "cash_and_equivalents": ["cash and cash equivalents", "cash and equivalents"],
    "operating_cash_flow": ["net cash flow from operating activities", "cash flow from operating activities", "operating cash flow", "cash from operations", "cfo"],
    "investing_cash_flow": ["cash flow from investing activities", "investing cash flow"],
    "financing_cash_flow": ["cash flow from financing activities", "financing cash flow"],
    "research_and_development": ["research and development expenses", "research and development expense", "research and development", "r&d", "r and d"],
    "gross_profit": ["gross profit"],
    "cost_of_revenue": ["cost of revenue", "cost of sales"],
    "basic_eps": ["basic earnings per share", "basic eps"],
    "diluted_eps": ["diluted earnings per share", "diluted eps"],
}


def question_as_of(question: str) -> tuple[datetime | None, str]:
    """An explicit question cutoff cannot silently be ignored by the API cutoff."""
    pattern = r"\bas\s+of\s+(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2}))?)"
    matches = list(re.finditer(pattern, question, re.I))
    if not matches: return None, question
    times=[]
    for m in matches:
        text=m[1]
        parsed=datetime.fromisoformat(text.replace("Z","+00:00"))
        if parsed.tzinfo is None: parsed=parsed.replace(tzinfo=timezone.utc)
        times.append(parsed.astimezone(timezone.utc))
    if len(set(times))!=1: raise InsufficientEvidence("Question contains conflicting as-of boundaries; specify one cutoff")
    return times[0], re.sub(pattern,"",question,flags=re.I)


def _metrics(question: str) -> list[str]:
    text=re.sub(r"[_-]"," ",question.casefold())
    found=[];occupied=[]
    aliases=sorted(((alias,metric) for metric,names in ALIASES.items() for alias in names),key=lambda x:-len(x[0]))
    for alias,metric in aliases:
        for match in re.finditer(r"(?<!\w)"+re.escape(alias)+r"(?!\w)",text):
            if any(match.start()<b and match.end()>a for a,b in occupied):continue
            occupied.append(match.span());found.append((match.start(),metric))
    if re.search(r"\b(?:eps|earnings per share)\b",text) and not any(m in {"basic_eps","diluted_eps"} for _,m in found):
        raise InsufficientEvidence("Specify basic EPS or diluted EPS; the share denominators differ")
    return list(dict.fromkeys(metric for _,metric in sorted(found)))


def _years(text: str) -> tuple[list[str], list[int]]:
    dates=re.findall(r"\b20\d{2}-\d{2}-\d{2}\b",text)
    text=re.sub(r"\b20\d{2}-\d{2}-\d{2}\b","",text)
    # A named filing vintage is not an additional operand period.
    text=re.sub(r"\b(?:fy\s*)?(?:20\d{2})\s+(?:form\s+)?10[ -]?k\b","",text,flags=re.I)
    ranges=list(re.finditer(r"\b(20\d{2})[-–](\d{2})\b",text))
    years=[int(m[1])//100*100+int(m[2]) for m in ranges]
    text=re.sub(r"\b20\d{2}[-–]\d{2}\b","",text)
    years.extend(map(int,re.findall(r"\b(?:fy\s*)?(20\d{2})\b",text,re.I)))
    return list(dict.fromkeys(dates)),sorted(set(years))


def plan_question(question: str, documents: list, *, as_of: datetime) -> dict:
    """Return explicit comparison/lookup selectors, or a reviewable clarification."""
    _,text=question_as_of(question)
    if re.search(r"\b(?:forecast|predict|projection|projected|estimate|expected|will|next\s+(?:fiscal\s+)?year|next\s+quarter|buy|sell|invest|recommendation|target price|fair value|dcf)\b",text,re.I):
        raise InsufficientEvidence("This workflow answers reported financial facts and arithmetic; valuation or trading judgments require a separate research workflow")
    if re.search(r"\b(?:q[1-4]|quarter|quarterly|ttm|trailing|monthly|month|cagr|average|median|combined|sum|aggregate|annualize|annualise|convert|multiply)\b",text,re.I):
        raise InsufficientEvidence("This planner supports reported annual/snapshot lookups and simple ratios/differences/growth; quarterly, forecast, CAGR, aggregation and currency-conversion questions require a separate explicit workflow")
    if re.search(r"\b(?:do not|don't|not)\s+(?:use|compare|calculate|show|report|include)\b",text,re.I):
        raise InsufficientEvidence("The question contains negated metric instructions; clarify the metric and calculation")
    metrics=_metrics(text)
    margin=re.search(r"\b(net|gross|operating)\s+(?:profit\s+)?margin\b",text,re.I)
    if margin:metrics=[{"net":"net_income","gross":"gross_profit","operating":"operating_income"}[margin[1].lower()],"revenue"]
    if not metrics:
        raise InsufficientEvidence("Name a supported metric, for example revenue growth, total assets, operating cash flow, basic EPS or diluted EPS")
    if re.search(r"\bprofit margin\b",text,re.I) and not margin:
        raise InsufficientEvidence("Specify net, gross or operating margin and the intended profit definition")
    chosen=[]
    for i,doc in enumerate(documents):
        if doc is None:continue
        words=re.findall(r"[a-z0-9]+",doc.entity_name.casefold())
        significant=[w for w in words if w not in {"inc","corp","corporation","ltd","limited","industries","company","the"}]
        names=[doc.entity_name,doc.entity_id.split(":",1)[-1]]+significant[:1]
        if any(re.search(r"(?<!\w)"+re.escape(n)+r"(?!\w)",text,re.I) for n in names if len(n)>=3): chosen.append((i,doc))
    if not chosen:chosen=[(i,d) for i,d in enumerate(documents) if d is not None]
    basis_words=set(re.findall(r"\b(consolidated|standalone)\b",text,re.I))
    if len(basis_words)==1:
        basis=next(iter(basis_words)).lower()
        chosen=[(i,d) for i,d in chosen if any(f.basis==basis for f in d.facts)]
    if not chosen:raise InsufficientEvidence("No supplied document matches the requested company and accounting basis")
    if len({d.entity_id for _,d in chosen})!=len(chosen):
        raise InsufficientEvidence("More than one document represents this issuer; select a single accounting basis/filing or provide explicit document selectors")
    if not any(f.available_at is not None and f.available_at<=as_of for _,d in chosen for f in d.facts):
        from quant_brain.core.financial_facts import NotAvailableAsOf
        raise NotAvailableAsOf("No figures in the selected filings are established as available by the requested cutoff")
    dates,years=_years(text)
    fiscal_years=bool(re.search(r"\bfy\s*20\d{2}\b|\bfiscal\b|\bfinancial year\b",text,re.I))
    growth=bool(re.search(r"\b(?:growth|grew|grow|change|changed|increase|increased|decrease|decreased|yoy|year[ -]over[ -]year|year on year)\b",text,re.I)) and not margin
    if re.search(r"\b(?:compare|versus|vs)\b",text,re.I) and len(dates or years)==2 and not margin:
        growth=True
    ratio=bool(margin or re.search(r"\b(?:ratio|divided by|divide)\b",text,re.I))
    if ratio and re.search(r"\binto\b",text,re.I):
        raise InsufficientEvidence("Use an explicit numerator divided by denominator; 'divide into' is ambiguous")
    difference=bool(re.search(r"\b(?:minus|subtract|difference between)\b",text,re.I))
    if re.search(r"\b(?:percentage|percent)\s+of\b|%\s+of\b",text,re.I):
        raise InsufficientEvidence("Use an explicit numerator divided by denominator; percentage-of wording is not supported by this ratio planner")
    if ratio and difference:
        raise InsufficientEvidence("Specify one arithmetic operation; mixed division and subtraction instructions are ambiguous")
    if margin and re.search(r"\b(?:growth|change|changed|increase|increased|decrease|decreased)\b",text,re.I):
        raise InsufficientEvidence("Margin changes require separate period ratios and an explicit change policy; request one period's margin")
    if difference and len(metrics)==1 and len(dates or years)==2:
        if re.search(r"\b(?:minus|subtract)\b",text,re.I):
            raise InsufficientEvidence("For ordered subtraction across years, provide explicit selectors; 'difference between' uses new minus old")
        growth=True;difference=False
    elif (ratio or difference) and growth:
        raise InsufficientEvidence("Specify a same-period ratio/difference or a period growth comparison, one operation at a time")
    if (ratio or difference) and len(metrics)!=2:raise InsufficientEvidence("A ratio or difference needs exactly two named metrics; specify both operands")
    if difference and re.search(r"\bsubtract\b",text,re.I):
        match=re.search(r"\bsubtract\s+(.+?)\s+from\s+(.+)",text,re.I)
        if not match or re.search(r"\bminus\b",text,re.I):
            raise InsufficientEvidence("Write 'subtract X from Y' or 'Y minus X' with two named metrics")
        left,right=_metrics(match[1]),_metrics(match[2])
        if len(left)!=1 or len(right)!=1 or left==right:
            raise InsufficientEvidence("Subtraction needs one unambiguous metric on each side of 'from'")
        metrics=[right[0],left[0]]
    comparisons=[];assumptions=[]
    def annual_or_instant(f):
        return f.period_type == "instant" or ((f.period_end-f.period_start).days+1 in {364,365,366,371}
                                               and not (f.fiscal_convention or "").startswith("TTM:"))
    def select(i,metric,end):
        starts={f.period_start.isoformat() for f in documents[i].facts
                if f.metric==metric and f.period_end.isoformat()==end and annual_or_instant(f)}
        if len(starts)!=1: raise InsufficientEvidence("Annual question period is ambiguous; provide explicit selectors")
        return {"document":i,"metric":metric,"period_end":end,"period_start":next(iter(starts))}
    for i,doc in chosen:
        def periods(metric):
            eligible=[f for f in doc.facts if f.metric==metric and annual_or_instant(f)]
            ends=sorted({f.period_end.isoformat() for f in eligible})
            if not ends:raise InsufficientEvidence(f"Requested metric {metric} is not supported or present in the selected {doc.entity_name} filing")
            if dates:
                if any(d not in ends for d in dates):raise InsufficientEvidence("A requested exact period is absent from the selected filing")
                return sorted(dates)
            if years:
                selected=[]
                for year in years:
                    matches=sorted({f.period_end.isoformat() for f in eligible if (f.fiscal_year==year if fiscal_years else f.period_end.year==year)})
                    if len(matches)!=1:raise InsufficientEvidence(f"Requested {'fiscal year' if fiscal_years else 'end-year'} {year} is absent, unlabelled or ambiguous for {metric}; specify an exact period end")
                    if re.search(r"\bcalendar\b",text,re.I):
                        matching=[f for f in eligible if f.period_end.isoformat()==matches[0]]
                        if any((f.period_end.month,f.period_end.day)!=(12,31) or (f.period_type=="duration" and (f.period_start.month,f.period_start.day)!=(1,1)) for f in matching):
                            raise InsufficientEvidence("The filing's fiscal period is not the requested January-December calendar year; no quarterly aggregation is inferred")
                    selected.extend(matches)
                if growth and len(selected)==1:
                    older=[d for d in ends if d<selected[0]]
                    if not older:raise InsufficientEvidence("No preceding annual comparison period is present in this filing")
                    selected=[older[-1],selected[0]]
                return selected
            count=2 if growth and not (ratio or difference) else 1
            if len(ends)<count:raise InsufficientEvidence("Not enough annual periods are present for this question")
            assumptions.append(f"{doc.entity_name}: use the latest {count} reported period(s) within the selected filing")
            return ends[-count:]
        if ratio or difference:
            selected=[periods(m) for m in metrics]
            if any(len(p)!=1 for p in selected) or selected[0]!=selected[1]:
                raise InsufficientEvidence("A same-period ratio/difference requires one common period for both metrics")
            comparisons.append({"operation":"ratio" if ratio else "difference","inputs":[select(i,m,p[0]) for m,p in zip(metrics,selected)]})
        else:
            for metric in metrics:
                ends=periods(metric)
                if growth:
                    if len(ends)!=2:raise InsufficientEvidence("Specify exactly two annual comparison periods")
                    comparisons.append({"operation":"compare_periods","inputs":[select(i,metric,end) for end in ends]})
                else:
                    comparisons.extend({"operation":"lookup","inputs":[select(i,metric,end)]} for end in ends)
    if not 1<=len(comparisons)<=20:raise InsufficientEvidence("Question exceeds the twenty-comparison limit; narrow the metrics or companies")
    warnings=[]
    if re.search(r"\b(?:why|drivers?|causes?)\b",text,re.I):warnings.append("Reported figures and arithmetic do not establish business causes; narrative drivers require separate cited evidence")
    return {"status":"planned","method":"bounded_financial_question_grammar_v2","comparisons":comparisons,"assumptions":list(dict.fromkeys(assumptions)),"warnings":warnings}
