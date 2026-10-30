"""Document -> typed facts -> guarded calculation -> answer -> owner-scoped evidence pack.

This bounded annual-statement workflow is deterministic. The legacy agent workflow
can call inspect_filing read-only; neither path labels source extraction as an audit.
"""
from __future__ import annotations

import base64
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from quant_brain.core import fact_engine
from quant_brain.core.fact_store import FactStore, FactStoreError
from quant_brain.core.financial_facts import Calculation, FinancialFact, SourceSnapshot, FactContractError, InsufficientEvidence, NotAvailableAsOf
from quant_brain.core.filing_parser import MAX_BYTES, PARSER_VERSION, ParsedFiling, parse_filing, timestamp


class _Strict(BaseModel):
    model_config=ConfigDict(extra="forbid")


class Document(_Strict):
    market: Literal["IN","US"] | None = None
    entity_id: str | None = Field(default=None,min_length=4,max_length=90)
    entity_name: str | None = Field(default=None,min_length=3,max_length=200)
    content_base64: str | None = Field(default=None,max_length=(MAX_BYTES+2)//3*4)
    url: str | None = Field(default=None,max_length=2000)
    source_url: str | None = Field(default=None,max_length=2000)
    available_at: str | None = Field(default=None,max_length=40)
    accession: str | None = Field(default=None,max_length=30)
    pages: list[int] | None = Field(default=None,max_length=100)
    basis: Literal["consolidated","standalone"] | None = None
    expected_period_end: date | None = None
    currency_hint: Literal["INR", "USD"] | None = None


class Selector(_Strict):
    document: int = Field(ge=0,le=2)
    metric: str = Field(min_length=1,max_length=100)
    period_end: date
    period_start: date | None = None
    basis: Literal["consolidated","standalone"] | None = None
    currency: Literal["INR","USD"] | None = None


class Comparison(_Strict):
    operation: Literal["lookup","ratio","difference","pct_change","compare_periods"]
    inputs: list[Selector] = Field(min_length=1,max_length=2)

    @model_validator(mode="after")
    def arity(self):
        if len(self.inputs) != (1 if self.operation == "lookup" else 2):
            raise ValueError("lookup requires one operand; arithmetic requires two")
        return self


def _display_result(value: str, unit: str) -> str:
    """Readable rounded text; exact Decimal results stay in Calculation.value."""
    number=Decimal(value)
    shown=format(number,",.4f").rstrip("0").rstrip(".")
    if number and Decimal(shown.replace(",",""))==0:
        shown=format(number,".4g")  # never turn a small nonzero result into a zero claim
    prefix="approximately " if Decimal(shown.replace(",",""))!=number else ""
    if unit.endswith(" ones"): unit=unit.removesuffix(" ones")
    return f"{prefix}{shown} {unit}"


class FilingRunStore(FactStore):
    """Immutable completed filing runs, independent of agent worker recovery.

    Run, snapshots, facts, calculations and links are committed in one transaction.
    """
    def _schema(self, connection):
        connection.execute("CREATE TABLE IF NOT EXISTS filing_runs (owner TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(owner,id))")

    def save_run(self, owner, run, snapshots, facts, calculations):
        self._check_key("owner",owner)
        self._check_key("job_id",run["id"])
        body=json.dumps(run,sort_keys=True)
        if len(body.encode())>2*1024*1024: raise ValueError("filing report exceeds 2 MiB")
        from quant_brain.core.research_workflow import ResearchReport
        ResearchReport.model_validate(run["report"])
        with self._connection() as c:
            c.execute("BEGIN IMMEDIATE")
            self._schema(c)
            count=c.execute("SELECT COUNT(*) FROM filing_runs WHERE owner=?",(owner,)).fetchone()[0]
            if count>=1000: raise ValueError("filing run limit reached (1000 per owner)")
            for snapshot in snapshots:
                previous=c.execute("SELECT * FROM fact_snapshots WHERE owner=? AND id=?",(owner,snapshot.id)).fetchone()
                if previous is not None:
                    old=self._decode(SourceSnapshot,previous,"snapshot")
                    if old.model_dump(exclude={"retrieved_at"}) != snapshot.model_dump(exclude={"retrieved_at"}):
                        raise ValueError("source metadata conflict; source identity must change for a revision")
                    snapshot=old
                self._put_in(c,"snapshot",self.MAX_SNAPSHOTS,owner,snapshot,run["id"])
            for fact in facts:
                self._put_in(c,"fact",self.MAX_FACTS,owner,fact,run["id"],self._fact_extra(fact))
            for calculation in calculations:
                self._put_in(c,"calculation",self.MAX_CALCULATIONS,owner,calculation,run["id"])
            c.execute("INSERT INTO filing_runs VALUES (?,?,?)",(owner,run["id"],body))

    def get_run(self, owner, run_id):
        with self._connection() as c:
            self._schema(c)
            row=c.execute("SELECT payload FROM filing_runs WHERE owner=? AND id=?",(owner,run_id)).fetchone()
            if row is None: return None
            try:
                run=json.loads(row["payload"])
                if run["id"]!=run_id or run["status"]!="completed": raise ValueError
                from quant_brain.core.research_workflow import ResearchReport
                ResearchReport.model_validate(run["report"])
                return run
            except (ValueError,KeyError,TypeError) as exc:
                raise FactStoreError("stored filing report is invalid") from exc


def _select(parsed: list[ParsedFiling | None], selector: Selector) -> FinancialFact:
    if selector.document>=len(parsed): raise ValueError("comparison refers to an unknown document index")
    if parsed[selector.document] is None: raise InsufficientEvidence("source document was not available for extraction")
    candidates=[f for f in parsed[selector.document].facts if f.metric==selector.metric and f.period_end==selector.period_end
                and (selector.period_start is None or f.period_start==selector.period_start)
                and (selector.basis is None or f.basis==selector.basis)
                and (selector.currency is None or f.currency==selector.currency)]
    if not candidates: raise InsufficientEvidence("requested metric/period/basis was not extracted from this document")
    # Repeated identical XBRL facts may appear in several tables. Conflicts never choose 'latest'.
    signatures={(fact_engine.normalize(f) if f.value is not None else None,f.kind,f.currency,f.period_start,f.period_end,f.period_type,f.fiscal_year,f.basis,f.metric_definition) for f in candidates}
    if len(signatures)!=1: raise InsufficientEvidence("multiple incompatible values or definitions match; specify the period, basis, currency or a different filing")
    return sorted(candidates,key=lambda f:f.source_locator)[0]


def load_document(document: Document, question: str = "", *, _body: bytes | None = None,
                  _retrieved_at: datetime | None = None, _processing: dict | None = None) -> ParsedFiling:
    if bool(document.content_base64)==bool(document.url): raise ValueError("supply exactly one of content_base64 or url")
    if document.url:
        if document.source_url and document.source_url!=document.url: raise ValueError("source_url must equal the downloaded URL")
        if _body is None:
            from quant_brain.core.filing_fetch import fetch_filing
            body=fetch_filing(document.url)
        else:
            body = _body
    else:
        try: body=base64.b64decode(document.content_base64,validate=True)
        except (ValueError,TypeError) as exc: raise ValueError("content_base64 is invalid") from exc
    import hashlib
    import re
    question_bases = set(re.findall(r"\b(consolidated|standalone)\b", question.lower()))
    if document.basis and len(question_bases)==1 and document.basis not in question_bases:
        raise InsufficientEvidence("Question reporting basis conflicts with document.basis")
    requested_basis = document.basis or (next(iter(question_bases)) if len(question_bases)==1 else None)
    market, entity_id, entity_name, accession = document.market, document.entity_id, document.entity_name, document.accession
    inferred_identity=False
    if body.lstrip().startswith(b"{"):
        try:
            metadata=json.loads(body.decode('utf-8-sig'))
            if not isinstance(metadata,dict): raise ValueError()
            if 'cik' in metadata and not re.fullmatch(r'[0-9]{1,10}',str(metadata['cik'])): raise ValueError()
        except (ValueError,TypeError,RecursionError):
            raise InsufficientEvidence('Malformed SEC JSON metadata; issuer identity could not be established') from None
        market=market or "US"
        if market == "US" and "cik" in metadata and "entityName" in metadata:
            entity_id=entity_id or f"US:{int(metadata['cik']):010}"
            entity_name=entity_name or metadata["entityName"]
            if not accession:
                explicit=set(re.findall(r"\b\d{10}-\d{2}-\d{6}\b",question))
                if len(explicit)==1: accession=explicit.pop()
                elif not explicit:
                    vintage=re.findall(r"\b(?:fy\s*)?(20\d{2})\s+(?:form\s+)?10[ -]?k\b",question,re.I)
                    if len(set(vintage))==1:
                        year=int(vintage[0])
                        candidates={r["accn"] for c in metadata.get("facts",{}).get("us-gaap",{}).values()
                                    for rows in c.get("units",{}).values() for r in rows
                                    if r.get("fy")==year and r.get("form") in {"10-K","10-K/A"}}
                        if len(candidates)==1: accession=candidates.pop()
    elif body.startswith(b"%PDF-") and market=="IN" and not entity_name:
        inferred_identity=True
        from quant_brain.core.filing_parser import _pdf_pages
        cover=_pdf_pages(body,[1])[0]["identity_text"][:2000]
        names=set(re.findall(r"To\s+The\s+Members\s+of\s+(.+?(?:Limited|Ltd\.?))\b",re.sub(r"\s+"," ",cover),re.I))
        if len(names)==1: entity_name=names.pop().strip()
    if market=="IN" and entity_name and not entity_id:
        inferred_identity=True
        entity_id="IN:DOC_"+hashlib.sha256(entity_name.casefold().encode()).hexdigest()[:20].upper()
    if not (market and entity_id and entity_name):
        raise InsufficientEvidence("Cannot establish document identity; supply market, entity_id and entity_name (US SEC JSON can supply CIK/name automatically)")
    parsed=parse_filing(body,market=market,entity_id=entity_id,entity_name=entity_name,
        source_url=document.url or document.source_url,available_at=document.available_at,
        accession=accession,pages=document.pages,
        source_kind="official_https_download" if document.url else "uploaded_filing",basis=requested_basis,
        retrieved_at=_retrieved_at,currency_hint=document.currency_hint,_processing=_processing,
        _identity_inferred=inferred_identity)
    if not document.url:
        parsed.warnings.append("Uploaded bytes and source URL association were supplied by caller; official-origin authenticity was not checked")
    if document.expected_period_end is not None:
        if not parsed.facts or max(f.period_end for f in parsed.facts) != document.expected_period_end:
            raise InsufficientEvidence("Report period does not match expected_period_end; refresh the selected report metadata")
    if document.market == "US" and document.accession and not body.lstrip().startswith(b"{"):
        parsed.warnings.append("Inline report accession was caller-selected; source bytes and expected period are retained for review")
    return parsed


def inspect_filings(documents: list[dict], comparisons: list[dict] | None = None, *, as_of: str | None = None,
                    question: str = "Compare the supplied annual financial statements", _loaded=None) -> dict:
    """Read-only pipeline. No database writes, model calls or free-form financial claims."""
    if not isinstance(documents,list) or not 1<=len(documents)<=3: raise ValueError("supply 1 to 3 filing documents")
    if comparisons is not None and (not isinstance(comparisons,list) or len(comparisons)>20): raise ValueError("supply up to 20 comparisons, or omit them to plan the question")
    if not isinstance(question,str) or not 1<=len(question.strip())<=12000: raise ValueError("question must contain 1 to 12000 characters")
    from quant_brain.core.filing_questions import question_as_of, plan_question
    question_boundary,_=question_as_of(question)
    supplied_boundary=timestamp(as_of)
    if question_boundary and supplied_boundary and question_boundary!=supplied_boundary:
        raise InsufficientEvidence("Question as-of date conflicts with the supplied as_of; use one explicit cutoff")
    boundary=supplied_boundary or question_boundary or datetime.now(timezone.utc)
    requests=[Comparison.model_validate(c) for c in (comparisons or [])]
    document_models=[Document.model_validate(d) for d in documents]
    if any(s.document>=len(document_models) for c in requests for s in c.inputs):
        raise ValueError("comparison refers to an unknown document index")
    parsed=[]; document_errors={}
    for index, document in enumerate(document_models):
        try:
            parsed.append(_loaded[index] if _loaded is not None else load_document(document,question))
        except FactContractError as exc:
            parsed.append(None)
            document_errors[index]={"code":exc.code,"reason":exc.message}
        except (KeyError,TypeError,AttributeError,RecursionError,OverflowError,ValueError) as exc:
            if isinstance(exc,ValueError) and 'content_base64' in str(exc):
                raise
            parsed.append(None)
            document_errors[index]={'code':'malformed_filing','reason':'Source structure, dates or required fields are invalid; no values were extracted from this document'}
    now=datetime.now(timezone.utc)
    admitted=[]; excluded=[]
    for doc in parsed:
        if doc is None: continue
        for fact in doc.facts:
            if boundary and (fact.available_at is None or fact.available_at>boundary):
                excluded.append(fact.id)
            else: admitted.append(fact)
    answers=[]; calculations=[]
    question_plan={"status":"explicit_selectors","method":"caller_supplied","comparisons":[r.model_dump(mode="json") for r in requests]}
    if not requests:
        try:
            if document_errors:
                first=next(iter(document_errors.values()))
                raise InsufficientEvidence("Question planning requires readable selected filings: "+first["reason"])
            question_plan=plan_question(question,parsed,as_of=boundary)
            requests=[Comparison.model_validate(c) for c in question_plan["comparisons"]]
        except FactContractError as exc:
            question_plan={"status":"needs_clarification","method":"bounded_financial_question_grammar_v2","reason":exc.message,"comparisons":[]}
            answers.append({"index":0,"status":"refused","code":exc.code,"reason":exc.message})
    for index,request in enumerate(requests):
        try:
            failed=next((document_errors[s.document] for s in request.inputs if s.document in document_errors),None)
            if failed:
                answers.append({"index":index,"status":"refused",**failed})
                continue
            inputs=[_select(parsed,s) for s in request.inputs]
            if boundary and any(f.id in excluded for f in inputs):
                raise NotAvailableAsOf("requested figures are not established as available by as_of")
            if request.operation=="lookup":
                f=inputs[0]
                if f.value is None: raise InsufficientEvidence("The source value is missing; a dash is not zero")
                answers.append({"index":index,"status":"computed","operation":"lookup",
                    "answer":f"{f.entity_id} {f.metric_definition or f.metric} ({f.period_end}): {f.raw_value} {f.raw_unit}; source {f.source_locator}",
                    "calculation_ids":[],"fact_ids":[f.id]})
                continue
            if inputs[0].entity_id != inputs[1].entity_id:
                from quant_brain.core.financial_facts import EntityMismatch
                raise EntityMismatch("Operands belong to different entities; compare each issuer's growth separately")
            if (any(f.kind=='per_share' for f in inputs)
                    and (len({parsed[s.document].snapshot.content_hash for s in request.inputs})>1
                         or any(parsed[s.document].snapshot.content_hash is None for s in request.inputs))):
                raise InsufficientEvidence('Cross-document per-share comparison requires independently established split/bonus adjustment consistency; use comparative values from one filing')
            if inputs[0].metric == inputs[1].metric and inputs[0].metric_definition != inputs[1].metric_definition:
                raise InsufficientEvidence("metric definitions differ; no silent reconciliation of accounting concepts")
            if request.operation=="compare_periods":
                results=fact_engine.compare_periods(*inputs,as_of=boundary)
                current=list(results.values())
            else:
                current=[fact_engine.calculate(request.operation,inputs,as_of=boundary)]
            calculations.extend(current)
            texts=[]
            for calc in current:
                texts.append(f"{inputs[0].entity_id} {calc.operation}: {inputs[0].metric} {inputs[0].raw_value} {inputs[0].raw_unit.removesuffix(' ones')} ({inputs[0].period_end}) and {inputs[1].metric} {inputs[1].raw_value} {inputs[1].raw_unit.removesuffix(' ones')} ({inputs[1].period_end}) = {_display_result(calc.value,calc.output_unit)}")
            answers.append({"index":index,"status":"computed","answer":"; ".join(texts),"calculation_ids":[c.id for c in current],"fact_ids":[f.id for f in inputs]})
        except FactContractError as exc:
            answers.append({"index":index,"status":"refused","code":exc.code,"reason":exc.message})
    sources={d.snapshot.id:d for d in parsed if d is not None and any(f.source_id==d.snapshot.id for f in admitted)}
    # A single source_id must have exactly one entity interpretation in a run.
    ids=[(d.snapshot.id,d.entity_id) for d in parsed if d is not None]
    if len({s for s,e in ids}) != len(set(ids)): raise ValueError("same document cannot be assigned to different entities")
    warnings=list(dict.fromkeys(w for d in parsed if d is not None for w in d.warnings))
    warnings.extend(question_plan.get("warnings",[]))
    warnings.extend(f"Document {i}: {e['code']}: {e['reason']}" for i,e in document_errors.items())
    if excluded: warnings.append(f"{len(excluded)} figures excluded: availability unknown or after as_of; excluded values are not returned or stored")
    from quant_brain.core.research_workflow import ResearchReport, Evidence, Claim, ClaimState
    source_excerpts={s:"\n".join(d.excerpts[f.id] for f in admitted if f.source_id==s) for s,d in sources.items()}
    evidence=[Evidence(id=s,url=d.snapshot.url or "urn:tool:quant_internal:inspect_filing",title=f"{d.entity_name}: {d.parser}",
        retrieved_at=d.snapshot.retrieved_at,published_at=d.snapshot.published_at,source_type="filing",
        excerpt=source_excerpts[s][:16000]) for s,d in sources.items()]
    by_id={f.id:f for f in admitted}
    derivations={fid:derivation for d in parsed if d is not None for fid,derivation in d.derivations.items()
                 if fid in by_id and all(i in by_id for i in derivation["input_fact_ids"])}
    for answer in answers:
        used=[fid for fid in answer.get("fact_ids",[]) if fid in derivations]
        if used:
            answer["derivation_fact_ids"]=used
            answer["answer"] += "; revenue is a derived sum of products, services and other operating revenue; see component source rows"
    claims=[]; states={}
    for answer in answers:
        if answer["status"]!="computed": continue
        c=Claim(id=f"filing_c{answer['index']}",text=answer["answer"],kind="calculation" if answer["calculation_ids"] or answer.get("derivation_fact_ids") else "fact",
            evidence_ids=sorted({by_id[fid].source_id for fid in answer["fact_ids"]}),method=",".join(answer["calculation_ids"] + (["revenue_components_v1"] if answer.get("derivation_fact_ids") else [])),
            assumptions=["Machine-extracted inputs require review against cited source locations"])
        claims.append(c)
        states[c.id]=ClaimState(state="source_extracted_calculated" if answer["calculation_ids"] or answer.get("derivation_fact_ids") else "source_extracted",reasons=["Deterministic extraction; arithmetic where requested; no independent source audit"],
            evidence_retrieval={eid:"retrieved" for eid in c.evidence_ids})
    markets={d.market for d in parsed if d is not None}; currencies={f.currency for f in admitted}
    computed=sum(a["status"]=="computed" for a in answers)
    summary="\n".join(a.get("answer") or f"Comparison {a['index']+1} refused ({a['code']}): {a['reason']}" for a in answers)
    report=ResearchReport(question=question.strip(),tickers=sorted({d.entity_id for d in parsed if d is not None}),depth="quick",created_at=now,
        market="IN" if markets=={"IN"} else "US" if markets=={"US"} else "MIXED",
        currency=next(iter(currencies)) if len(currencies)==1 else "MIXED" if currencies else "UNKNOWN",market_timezone="UTC",
        summary=summary,outcome="supported" if computed==len(answers) and not question_plan.get("warnings") else "mixed" if computed else "insufficient_evidence",
        confidence="moderate" if computed else "low",claims=claims,evidence=evidence,verified_claim_ids=[],
        verification_basis="deterministic_extraction",assumptions=["Reported annual flows, annual snapshot balances and EPS; issuer statements are not independently audited by this software"]+question_plan.get("assumptions",[]),
        warnings=warnings,disagreements=[],agent_findings={},invocation_count=0,as_of=boundary or now,
        run_metadata={"workflow":"filing_to_answer","parser_version":PARSER_VERSION,"model":None,"model_calls":0,
                      "as_of_enforced":True,"comparisons":answers,"excluded_fact_count":len(excluded),
                      "question_plan":question_plan,
                      "comparison_coverage":{"requested":len(answers),"computed":computed,"refused":len(answers)-computed},
                      "document_failures":document_errors,
                      "page_selections":{str(i):d.page_selection for i,d in enumerate(parsed) if d is not None and d.page_selection},
                      "derivations":derivations,
                      "source_locators":{f.id:{"locator":f.source_locator,"excerpt":sources[f.source_id].excerpts[f.id]} for f in admitted},
                      "cost_usd":0,"cost_basis":"no_paid_model_or_data_calls; local compute and network costs not measured"},
        claim_states=states,source_retrievals={s:{"status":"retrieved","sha256":d.snapshot.content_hash,
            "scope":"Exact input bytes parsed; uploaded URL association and issuer truth are not authenticated",
            "retrieved_at":d.snapshot.retrieved_at.isoformat(),"published_at":d.snapshot.published_at.isoformat() if d.snapshot.published_at else None,
            "text_excerpt":source_excerpts[s][:16000],"truncated":len(source_excerpts[s])>16000} for s,d in sources.items()})
    return {"report":report.model_dump(mode="json"),"answers":answers,
            "facts":[f.model_dump(mode="json") for f in admitted],
            "snapshots":[d.snapshot.model_dump(mode="json") for d in sources.values()],
            "calculations":[c.model_dump(mode="json") for c in dict((c.id,c) for c in calculations).values()]}


class FilingService:
    def __init__(self,path=None): self.store=FilingRunStore(path)

    def analyze(self,owner:str,documents:list[dict],comparisons:list[dict]|None=None,*,as_of:str|None=None,question:str="Compare the supplied annual financial statements"):
        if not owner: raise ValueError("Authentication required for filing analysis")
        result=inspect_filings(documents,comparisons,as_of=as_of,question=question)
        return self._save_completed(owner,result,question)

    def review_earnings(self,owner,document,company_type,*,as_of=None):
        if not owner: raise ValueError("Authentication required for filing analysis")
        from quant_brain.core.earnings_review import review_document_earnings
        result=review_document_earnings(document,company_type,as_of)
        return self._save_completed(owner,result,"Annual earnings evidence review")

    def _save_completed(self,owner,result,question):
        run={"id":"filing-"+str(uuid.uuid4()),"status":"completed","stage":"completed",
             "question":question,"tickers":result["report"]["tickers"],"report":result["report"]}
        self.store.save_run(owner,run,[SourceSnapshot.model_validate(s) for s in result["snapshots"]],
            [FinancialFact.model_validate(f) for f in result["facts"]],[Calculation.model_validate(c) for c in result["calculations"]])
        return {"job_id":run["id"],"status":"completed",**result}
