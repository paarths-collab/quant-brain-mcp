"""Point-in-time company financial facts and conservative trailing-year derivations."""
from __future__ import annotations
import hashlib
import json
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal, localcontext
from quant_brain.core.fact_store import FactStore
from quant_brain.core.fact_engine import normalize, calculate, _fmt
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence, FactContractError

ADDITIVE = {'revenue', 'net_income', 'profit_including_nci', 'operating_income', 'gross_profit', 'cost_of_revenue', 'operating_cash_flow', 'investing_cash_flow', 'financing_cash_flow', 'research_and_development', 'profit_after_tax'}


def period_class(f):
    if f.period_type == 'instant': return 'instant'
    if (f.fiscal_convention or '').startswith('TTM:'): return 'ttm'
    days = (f.period_end - f.period_start).days + 1
    if 89 <= days <= 92 or (f.fiscal_convention == '52_53_week' and days in (91, 98)): return 'quarterly'
    if days in (365, 366) or (f.fiscal_convention == '52_53_week' and days in (364, 371)): return 'annual'
    if 175 <= days <= 280: return 'ytd'
    return 'unsupported'


def quarter_alignment(a, b, mode):
    if period_class(a) != 'quarterly' or period_class(b) != 'quarterly': return False
    if mode == 'qoq': return b.period_start == a.period_end + timedelta(days=1)
    if mode == 'yoy':
        return 350 <= (b.period_end-a.period_end).days <= 380 and abs((b.period_start-a.period_start).days - (b.period_end-a.period_end).days) <= 7
    raise ValueError('unknown comparison mode')


def _time(s):
    if not isinstance(s, str): raise ValueError('as_of must be an aware ISO timestamp')
    d = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if d.tzinfo is None or d.utcoffset() is None: raise ValueError('as_of must be timezone-aware')
    d = d.astimezone(timezone.utc)
    if d > datetime.now(timezone.utc): raise ValueError('as_of must not be in the future')
    return d


class CompanyFinancials:
    def __init__(self, path=None): self.store = FactStore(path)

    def _items(self, owner, entity, as_of, basis, currency):
        cutoff = _time(as_of)
        result = []
        for f in self.store.list_facts(owner, entity_id=entity):
            if f.basis != basis or (currency is not None and f.currency != currency) or f.value is None: continue
            if f.available_at is None or f.available_at > cutoff or f.period_end > cutoff.date(): continue
            s = self.store.get_snapshot(owner, f.source_id)
            if not s or s.provider == 'derived_quarter' or (s.published_at is not None and s.published_at > cutoff): continue
            result.append((f,s))
        return result

    def _revisions(self, items, warnings=None):
        groups = {}
        for f,s in items:
            key = (f.metric, f.period_start, f.period_end, f.period_type, f.fiscal_convention, f.currency, f.kind, f.metric_definition, f.basis)
            groups.setdefault(key, []).append((f,s))
        out = []
        for group in groups.values():
            latest = max(f.available_at for f,_ in group)
            selected = [(f,s) for f,s in group if f.available_at == latest]
            signatures = {(normalize(f), f.kind, f.currency, f.basis, f.metric_definition) for f,_ in selected}
            if len(signatures) > 1: raise InsufficientEvidence('equally dated conflicting revisions')
            if warnings is not None and any(normalize(f) != normalize(selected[0][0]) for f,s in group if f.available_at < latest):
                warnings.append(f'{selected[0][0].metric} {selected[0][0].period_start} to {selected[0][0].period_end}: earlier available values differ; later value selected (not necessarily a restatement). Earlier fact IDs: ' + ', '.join(f.id for f,s in group if f.available_at < latest and normalize(f) != normalize(selected[0][0])))
            out.append(sorted(selected, key=lambda x:x[0].id)[0])
        return out

    def _view(self, f, s, ids=None, derivation=None):
        return {'fact':f.model_dump(mode='json'), 'snapshot':s.model_dump(mode='json'), 'normalized_value':_fmt(normalize(f)), 'source_fact_ids':ids or [f.id], 'derivation':derivation}

    def _compatible(self, facts, weekly=False):
        conventions = {f.fiscal_convention for f in facts}
        weekly_compatible = weekly and conventions <= {'52_53_week', 'calendar_annual'} and '52_53_week' in conventions
        if len({(f.entity_id,f.metric,f.metric_definition,f.basis,f.currency,f.kind) for f in facts}) != 1 or (len(conventions) > 1 and not weekly_compatible):
            raise InsufficientEvidence('ambiguous metric definitions, units, basis, or fiscal conventions')

    def _quarters(self, owner, items, metric, warnings=None):
        relevant = [(f,s) for f,s in items if f.metric == metric]
        quarters = [(f,s) for f,s in relevant if period_class(f)=='quarterly']
        sources = {f.id: [f.id] for f,s in quarters}
        # Only derive a cumulative period when the immediately preceding cumulative
        # period shares its fiscal start and ends roughly one quarter earlier.
        cumulative = [(f,s) for f,s in relevant if period_class(f) in ('quarterly','ytd','annual')]
        for end, es in cumulative:
            if period_class(end) not in ('ytd','annual'): continue
            candidates = [(start,ss) for start,ss in cumulative if start.period_start == end.period_start and 89 <= (end.period_end-start.period_end).days <= 98]
            if len(candidates) != 1: continue
            start, ss = candidates[0]
            # Different filing vintages may contain restated comparative figures.
            if start.source_id != end.source_id and not (ss.document_id and ss.document_id == es.document_id) and not (ss.content_hash and ss.content_hash == es.content_hash): continue
            try: self._compatible([start,end], weekly=True)
            except InsufficientEvidence: continue
            qstart = start.period_end + timedelta(days=1)
            with localcontext() as ctx:
                ctx.prec=80
                raw=_fmt(normalize(end)-normalize(start))
            ids=[start.id,end.id]
            digest=hashlib.sha256(json.dumps([start.model_dump(mode='json'),end.model_dump(mode='json')],sort_keys=True,separators=(',',':')).encode()).hexdigest()
            source='derived-quarter-source-'+digest
            pub=max([x.published_at for x in (ss,es) if x.published_at] or [start.available_at,end.available_at])
            snap=SourceSnapshot(id=source,provider='derived_quarter',retrieved_at=max(ss.retrieved_at,es.retrieved_at),published_at=pub,content_hash=digest)
            q=FinancialFact(id='derived-quarter-'+digest,entity_id=end.entity_id,metric=end.metric,metric_definition=end.metric_definition,value=raw,scale='ones',kind=end.kind,currency=end.currency,raw_value=raw,raw_unit='derived ones',period_start=qstart,period_end=end.period_end,period_type='duration',fiscal_convention=end.fiscal_convention,basis=end.basis,available_at=max(start.available_at,end.available_at),source_id=source,source_locator='derived from '+', '.join(ids),extraction_status='unverified')
            if period_class(q) != 'quarterly': continue
            self.store.add_batch(owner,snapshots=[snap],facts=[q])
            quarters.append((q,snap)); sources[q.id]=ids
        grouped = {}
        for f,s in quarters: grouped.setdefault((f.period_start, f.period_end), []).append((f,s))
        chosen = []
        for group in grouped.values():
            # A later filing in a different stream is not a revision of this stream.
            self._compatible([f for f,s in group], weekly=True)
            latest = max(f.available_at for f,s in group)
            current = [(f,s) for f,s in group if f.available_at == latest]
            self._compatible([f for f,s in current], weekly=True)
            if len({normalize(f) for f,s in current}) > 1:
                raise InsufficientEvidence('equally dated conflicting quarterly revisions')
            if warnings is not None and any(normalize(f) != normalize(current[0][0]) for f,s in group if f.available_at < latest):
                warnings.append(f'{metric} {current[0][0].period_start} to {current[0][0].period_end}: earlier quarterly values differ; later value selected (not necessarily a restatement). Earlier fact IDs: ' + ', '.join(f.id for f,s in group if f.available_at < latest and normalize(f) != normalize(current[0][0])))
            chosen.append(sorted(current, key=lambda x:x[0].id)[0])
        return sorted(chosen, key=lambda x:x[0].period_end), sources

    def _ttm(self, owner, items, metric, period_end=None):
        if metric not in ADDITIVE: raise InsufficientEvidence('TTM requires an additive flow metric')
        quarters, sources = self._quarters(owner, items, metric)
        if period_end is not None: quarters = [x for x in quarters if x[0].period_end.isoformat() <= str(period_end)]
        if len(quarters)<4: raise InsufficientEvidence('TTM needs four contiguous quarters; evidence gap')
        chosen = quarters[-4:]; fs = [x[0] for x in chosen]
        weekly = any(f.fiscal_convention == '52_53_week' and period_class(f)=='annual' for f,s in items)
        self._compatible(fs, weekly=weekly)
        if any(not quarter_alignment(a,b,'qoq') for a,b in zip(fs,fs[1:])): raise InsufficientEvidence('TTM needs four contiguous quarters; evidence gap')
        if fs[0].kind not in ('monetary','count'): raise InsufficientEvidence('TTM requires additive values')
        ids=list(dict.fromkeys(i for f in fs for i in sources[f.id])); payload=json.dumps([f.model_dump(mode='json') for f in fs],sort_keys=True,separators=(',',':'))
        digest=hashlib.sha256(payload.encode()).hexdigest(); source='derived-ttm-source-'+digest; fid='derived-ttm-'+digest
        with localcontext() as ctx:
            ctx.prec=80
            value=sum((normalize(f) for f in fs), Decimal(0)); raw=_fmt(value)
        snapshot=SourceSnapshot(id=source,provider='derived_ttm',retrieved_at=max(s.retrieved_at for _,s in chosen),published_at=max([s.published_at for _,s in chosen if s.published_at] or [f.available_at for f in fs]),content_hash=digest)
        fact=FinancialFact(id=fid,entity_id=fs[0].entity_id,metric=metric,metric_definition=fs[0].metric_definition,value=raw,scale='ones',kind=fs[0].kind,currency=fs[0].currency,raw_value=raw,raw_unit='derived ones',period_start=fs[0].period_start,period_end=fs[-1].period_end,period_type='duration',fiscal_convention='TTM:'+(fs[0].fiscal_convention or 'unspecified'),basis=fs[0].basis,available_at=max(f.available_at for f in fs),source_id=source,source_locator='derived from '+', '.join(ids),extraction_status='unverified')
        self.store.add_batch(owner, snapshots=[snapshot], facts=[fact])
        return self._view(fact,snapshot,ids,{'operation':'sum_four_quarters','source_fact_ids':ids})

    def select(self, owner, entity_id, metric, as_of, period='annual', basis='consolidated', currency=None, period_end=None):
        if period not in ('annual','quarterly','ttm','instant'): raise ValueError('unsupported period')
        if basis not in ('consolidated','standalone','not_applicable'): raise ValueError('basis must be specified')
        items=[(f,s) for f,s in self._items(owner,entity_id,as_of,basis,currency) if f.metric==metric and not (f.fiscal_convention or '').startswith('TTM:')]
        if period in ('annual','instant'):
            items=[(f,s) for f,s in items if period_class(f)==period and (period_end is None or f.period_end.isoformat()==str(period_end))]
            if items:
                latest_end=max(f.period_end for f,s in items)
                items=[(f,s) for f,s in items if f.period_end==latest_end]
        revision_warnings=[]
        items=self._revisions(items, revision_warnings)
        if not items: raise InsufficientEvidence('no available facts for metric')
        if period=='ttm':
            result = self._ttm(owner,items,metric,period_end)
            if revision_warnings: result['warnings'] = revision_warnings
            return result
        sources = {}
        if period == 'quarterly' and metric in ADDITIVE:
            matches, sources = self._quarters(owner, items, metric, revision_warnings)
        else:
            matches=[(f,s) for f,s in items if period_class(f)==period]
        matches=[(f,s) for f,s in matches if period_end is None or f.period_end.isoformat()==str(period_end)]
        if not matches: raise InsufficientEvidence('no available fact for requested period')
        latest = max(f.period_end for f,s in matches)
        candidates = [(f,s) for f,s in matches if f.period_end == latest]
        self._compatible([f for f,s in candidates])
        f,s=max(candidates,key=lambda x:(x[0].available_at,x[0].id))
        ids=sources.get(f.id, [f.id])
        result = self._view(f,s,ids,{'operation':'cumulative_difference','source_fact_ids':ids} if len(ids)>1 else None)
        if revision_warnings: result['warnings'] = revision_warnings
        return result

    def get_company_financials(self, owner, entity_id, as_of, basis='consolidated', currency=None, metric=None):
        warnings=[]
        items=self._revisions([(f,s) for f,s in self._items(owner,entity_id,as_of,basis,currency) if metric is None or f.metric == metric], warnings); metrics=sorted({f.metric for f,s in items}); rows=[]; comparisons=[]; ttm=[]
        for metric in metrics[:100]:
            subset=[(f,s) for f,s in items if f.metric==metric and not (f.fiscal_convention or '').startswith('TTM:')]
            if not subset: continue
            subset=sorted(subset,key=lambda x:x[0].period_end,reverse=True)[:40]
            derived, sources = self._quarters(owner, subset, metric, warnings) if metric in ADDITIVE else ([(f,s) for f,s in subset if period_class(f)=='quarterly'], {})
            rows.extend(self._view(f,s) for f,s in subset if period_class(f) in ('annual','instant'))
            rows.extend(self._view(f,s,sources.get(f.id),{'operation':'cumulative_difference','source_fact_ids':sources[f.id]} if len(sources.get(f.id,[]))>1 else None) for f,s in derived)
            quarters=sorted([f for f,s in derived],key=lambda f:f.period_end)
            if quarters:
                new=quarters[-1]
                for mode in ('qoq','yoy'):
                    candidates=[f for f in quarters[:-1] if quarter_alignment(f,new,mode)]
                    try:
                        if len(candidates)!=1: raise InsufficientEvidence('aligned quarter unavailable or ambiguous')
                        self._compatible([candidates[0], new])
                        calc=calculate('pct_change',[candidates[0],new],as_of=_time(as_of))
                        comparisons.append({'metric':metric,'period':mode,'calculation':calc.model_dump(mode='json')})
                    except (FactContractError, ValueError) as e:
                        comparisons.append({'metric':metric,'period':mode,'unavailable':{'code':'insufficient_evidence','message':str(e)}})
            if metric in ADDITIVE:
                try: ttm.append(self._ttm(owner,subset,metric))
                except InsufficientEvidence: warnings.append(f'{metric}: TTM unavailable; evidence gap or incompatible quarters')
        return {'entity_id':entity_id,'as_of':as_of,'rows':rows,'comparisons':comparisons,'ttm':ttm,'warnings':warnings}
