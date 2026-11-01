"""Evidence-backed screening, peer comparison, scenarios, and guidance tracking."""
from __future__ import annotations
import hashlib, json, uuid
from datetime import date, datetime, timezone
from decimal import Decimal, localcontext
from quant_brain.core.company_financials import CompanyFinancials, period_class
from quant_brain.core.fact_store import FactStore
from quant_brain.core.fact_engine import normalize, _fmt
from quant_brain.core.financial_facts import FinancialFact, SourceSnapshot, InsufficientEvidence, parse_decimal, SCALE_FACTORS


def text(v, name, limit=200):
    if not isinstance(v,str) or not v.strip() or len(v.strip())>limit: raise ValueError(f'invalid {name}')
    return v.strip()

def number(v, name):
    if not isinstance(v,str): raise ValueError(f'{name} must be a decimal string')
    return parse_decimal(v,name)

def cutoff(v):
    if not isinstance(v,str) or len(v)>40 or 'T' not in v: raise ValueError('invalid as_of')
    d=datetime.fromisoformat(v.replace('Z','+00:00'))
    if d.tzinfo is None or d.utcoffset() is None or d>datetime.now(timezone.utc): raise ValueError('as_of must be timezone-aware and not future')
    return d

def entities(values):
    if not isinstance(values,list) or not 1<=len(values)<=25: raise ValueError('one to 25 entities required')
    out=[text(v,'entity_id') for v in values]
    if len(set(out))!=len(out): raise ValueError('duplicate entity')
    return out

class ResearchAnalytics:
    def __init__(self,path=None):
        self.store=FactStore(path); self.financials=CompanyFinancials(path)

    def _metric(self,owner,entity,metric,as_of,period,basis,currency):
        ratios={'net_margin':('net_income','revenue',Decimal(100),'percent'), 'operating_margin':('operating_income','revenue',Decimal(100),'percent'), 'cash_conversion':('operating_cash_flow','net_income',Decimal(1),'ratio'), 'debt_to_equity':('total_debt','stockholders_equity',Decimal(1),'ratio'), 'liabilities_to_equity':('total_liabilities','stockholders_equity',Decimal(1),'ratio')}
        if metric in ratios:
            a,b,mult,unit=ratios[metric]
            if metric in ('debt_to_equity','liabilities_to_equity') and period != 'instant': raise InsufficientEvidence('balance-sheet ratios require instant periods')
            x=self.financials.select(owner,entity,a,as_of,period,basis,currency)
            y=self.financials.select(owner,entity,b,as_of,period,basis,currency,period_end=x['fact']['period_end'])
            xf,yf=x['fact'],y['fact']
            if any(xf[k]!=yf[k] for k in ('period_start','period_end','currency','basis','kind')) or xf['kind']!='monetary': raise InsufficientEvidence('incompatible periods or units')
            den=Decimal(y['normalized_value'])
            if den==0: raise InsufficientEvidence('zero denominator')
            if metric in ('cash_conversion','debt_to_equity','liabilities_to_equity') and den<0: raise InsufficientEvidence('denominator must be positive for this ratio')
            with localcontext() as ctx:
                ctx.prec=80; value=Decimal(x['normalized_value'])/den*mult
            return {'value':_fmt(value),'unit':unit,'source_fact_ids':x['source_fact_ids']+y['source_fact_ids'],'calculation':{'operation':metric,'inputs':[x,y]},'period_start':xf['period_start'],'period_end':xf['period_end']}
        if metric=='revenue_growth_yoy':
            if period not in ('annual','quarterly'): raise InsufficientEvidence('year-on-year growth requires annual or quarterly periods')
            cur=self.financials.select(owner,entity,'revenue',as_of,period,basis,currency)
            end=date.fromisoformat(cur['fact']['period_end'])
            candidates=[]
            for row in self.financials.get_company_financials(owner,entity,as_of,basis,currency,metric='revenue')['rows']:
                f=FinancialFact.model_validate(row['fact'])
                if f.metric=='revenue' and period_class(f)==period and 350 <= (end-f.period_end).days <= 380: candidates.append(f.period_end.isoformat())
            if len(set(candidates))!=1: raise InsufficientEvidence('prior comparable period unavailable or ambiguous')
            old=self.financials.select(owner,entity,'revenue',as_of,period,basis,currency,period_end=candidates[0])
            a,b=cur['fact'],old['fact']
            if any(a[k]!=b[k] for k in ('currency','basis','kind','metric_definition')) or abs((date.fromisoformat(a['period_start'])-date.fromisoformat(b['period_start'])).days-(end-date.fromisoformat(b['period_end'])).days)>7: raise InsufficientEvidence('prior period is not comparable')
            den=Decimal(old['normalized_value'])
            if den<=0: raise InsufficientEvidence('prior revenue must be positive')
            with localcontext() as ctx:
                ctx.prec=80; value=(Decimal(cur['normalized_value'])-den)/den*100
            return {'value':_fmt(value),'unit':'percent','source_fact_ids':old['source_fact_ids']+cur['source_fact_ids'],'calculation':{'operation':'revenue_growth_yoy','inputs':[old,cur]},'period_start':a['period_start'],'period_end':a['period_end']}
        v=self.financials.select(owner,entity,metric,as_of,period,basis,currency)
        f=v['fact']; unit=(f['currency']+' ones' if f['kind']=='monetary' else (f['currency']+'/share' if f['kind']=='per_share' else f['kind']))
        return {'value':v['normalized_value'],'unit':unit,'source_fact_ids':v['source_fact_ids'],'calculation':v,'period_start':f['period_start'],'period_end':f['period_end']}

    def screen_companies(self,owner,entity_ids,rules,as_of):
        text(owner,'owner'); cutoff(as_of); ids=entities(entity_ids)
        if not isinstance(rules,list) or not 1<=len(rules)<=20: raise ValueError('one to 20 rules required')
        parsed=[]
        for r in rules:
            if not isinstance(r,dict) or set(r)-{'id','metric','operator','threshold','period','basis','currency'}: raise ValueError('invalid rule')
            rid=text(r.get('id'),'rule id'); metric=text(r.get('metric'),'metric'); op=r.get('operator'); threshold=number(r.get('threshold'),'threshold')
            if op not in ('gte','lte') or r.get('period','annual') not in ('annual','quarterly','ttm','instant') or r.get('basis','consolidated') not in ('consolidated','standalone','not_applicable'): raise ValueError('invalid rule')
            if r.get('currency') is not None: text(r['currency'],'currency',3)
            parsed.append((rid,metric,op,threshold,r))
        if len({r[0] for r in parsed})!=len(parsed): raise ValueError('duplicate rule id')
        companies=[]
        for entity in ids:
            rows=[]
            for rid,metric,op,threshold,r in parsed:
                row={'id':rid,'metric':metric,'operator':op,'threshold':str(threshold),'status':'unknown','value':None,'unit':None,'source_fact_ids':[],'calculation':None,'reason':None}
                try:
                    result=self._metric(owner,entity,metric,as_of,r.get('period','annual'),r.get('basis','consolidated'),r.get('currency'))
                    if (result['unit'].endswith(' ones') or result['unit'].endswith('/share')) and r.get('currency') is None: raise InsufficientEvidence('monetary criteria require an explicit currency')
                    row.update(result); value=Decimal(result['value']); row['status']='pass' if (value>=threshold if op=='gte' else value<=threshold) else 'fail'
                except InsufficientEvidence as exc: row['reason']=str(exc)
                rows.append(row)
            status='fail' if any(x['status']=='fail' for x in rows) else ('unknown' if any(x['status']=='unknown' for x in rows) else 'pass')
            companies.append({'entity_id':entity,'status':status,'criteria':rows})
        return {'companies':companies,'warnings':['Inputs may be unverified and criteria are caller-selected.']}

    def compare_peers(self,owner,entity_ids,metrics,as_of,period='annual',basis='consolidated',currency=None):
        text(owner,'owner'); cutoff(as_of); ids=entities(entity_ids)
        if not isinstance(metrics,list) or not 1<=len(metrics)<=20: raise ValueError('one to 20 metrics required')
        metrics=[text(m,'metric') for m in metrics]
        if len(set(metrics))!=len(metrics): raise ValueError('duplicate metric')
        if period not in ('annual','quarterly','ttm','instant') or basis not in ('consolidated','standalone','not_applicable'): raise ValueError('invalid period or basis')
        rows=[]
        for entity in ids:
            values=[]
            for metric in metrics:
                try: values.append({'metric':metric,'status':'available','reason':None,**self._metric(owner,entity,metric,as_of,period,basis,currency)})
                except InsufficientEvidence as exc: values.append({'metric':metric,'status':'unknown','value':None,'reason':str(exc),'source_fact_ids':[]})
            rows.append({'entity_id':entity,'metrics':values})
        different=any(len({(r['metrics'][i].get('period_start'),r['metrics'][i].get('period_end')) for r in rows if r['metrics'][i]['status']=='available'})>1 for i in range(len(metrics)))
        currencies_differ=any(len({r['metrics'][i].get('unit') for r in rows if r['metrics'][i]['status']=='available' and (r['metrics'][i].get('unit','').endswith(' ones') or r['metrics'][i].get('unit','').endswith('/share'))})>1 for i in range(len(metrics)))
        def definitions(value):
            if not isinstance(value, dict): return []
            if isinstance(value.get('fact'), dict):
                fact=value['fact']
                return [(fact.get('metric'),fact.get('metric_definition'),fact.get('kind'),fact.get('basis'))]
            result=[]
            for item in value.get('inputs', []): result.extend(definitions(item))
            return result
        definitions_differ=any(len({tuple(sorted(definitions(r['metrics'][i].get('calculation', {}))))
                                   for r in rows if r['metrics'][i]['status']=='available'})>1
                               for i in range(len(metrics)))
        return {'rows':rows,'comparison_compatible':not (different or currencies_differ or definitions_differ),
                'warnings':['Inputs may be unverified.']+(['Periods differ across peers; values are not necessarily like-for-like.'] if different else [])+(['Currencies differ across peers; values are not directly comparable.'] if currencies_differ else [])+(['Metric definitions differ across peers; values are not directly comparable.'] if definitions_differ else [])}

    def valuation_scenarios(self,owner,entity_id,base_fact_id,shares_outstanding,net_debt,scenarios,as_of,market_cap=None,cash_flow_basis=None,ocf_proxy=False):
        text(owner,'owner'); text(entity_id,'entity_id'); text(base_fact_id,'base_fact_id'); time=cutoff(as_of)
        if cash_flow_basis not in ('fcff','fcfe'): raise ValueError('cash_flow_basis must be fcff or fcfe')
        if type(ocf_proxy) is not bool: raise ValueError('ocf_proxy must be a boolean')
        shares=number(shares_outstanding,'shares_outstanding'); debt=number(net_debt,'net_debt')
        if shares<=0: raise ValueError('shares must be positive')
        if not isinstance(scenarios,list) or not 1<=len(scenarios)<=9: raise ValueError('one to nine scenarios required')
        f=self.store.get_fact(owner,base_fact_id); source=self.store.get_snapshot(owner,f.source_id) if f else None
        if not f or not source or f.entity_id!=entity_id or f.metric not in ('free_cash_flow','operating_cash_flow') or f.kind!='monetary' or not f.currency or f.value is None or normalize(f)<=0 or period_class(f) not in ('annual','ttm') or f.available_at is None or f.available_at>time or f.period_end>time.date() or (source.published_at and source.published_at>time): raise InsufficientEvidence('eligible cash flow fact not available')
        definition=(f.metric_definition or '').lower()
        if (cash_flow_basis=='fcff' and ('fcfe' in definition or 'cash flow to equity' in definition or 'cash flow to shareholders' in definition)) or (cash_flow_basis=='fcfe' and ('fcff' in definition or 'cash flow to firm' in definition or 'cash flow to the firm' in definition)):
            raise ValueError('cash flow definition contradicts selected basis')
        if f.metric=='operating_cash_flow' and not ocf_proxy: raise ValueError('operating cash flow requires explicit ocf_proxy')
        base=normalize(f); parsed=[]
        for s in scenarios:
            if not isinstance(s,dict) or set(s)-{'name','growth_rate','discount_rate','terminal_growth','years'}: raise ValueError('invalid scenario')
            name=text(s.get('name'),'scenario name'); g=number(s.get('growth_rate'),'growth'); d=number(s.get('discount_rate'),'discount'); t=number(s.get('terminal_growth'),'terminal growth'); years=s.get('years',5)
            if not (Decimal('-.9')<=g<=1 and 0<d<=1 and Decimal('-.05')<=t<=Decimal('.15') and d>t and type(years) is int and 1<=years<=20): raise ValueError('scenario assumptions out of range')
            parsed.append((name,g,d,t,years))
        def calc(g,d,t,years):
            flow=base; flows=[]; pv=Decimal(0)
            for year in range(1,years+1):
                flow*=1+g; discounted=flow/(1+d)**year; pv+=discounted
                flows.append({'year':year,'projected_flow':_fmt(flow),'present_value':_fmt(discounted)})
            terminal=flow*(1+t)/(d-t); terminal_pv=terminal/(1+d)**years
            return flows,terminal,terminal_pv,pv+terminal_pv
        output=[]
        with localcontext() as ctx:
            ctx.prec=80
            for name,g,d,t,years in parsed:
                flows,terminal,tpv,present_value=calc(g,d,t,years); equity=present_value-debt if cash_flow_basis=='fcff' else present_value
                result={'name':name,'growth_rate':str(g),'discount_rate':str(d),'terminal_growth':str(t),'years':years,'flows':flows,'terminal_value':_fmt(terminal),'terminal_present_value':_fmt(tpv),'enterprise_value':_fmt(present_value) if cash_flow_basis=='fcff' else None,'equity_value':_fmt(equity),'per_share':_fmt(equity/shares)}
                if market_cap is not None:
                    target=number(market_cap,'market_cap')+(debt if cash_flow_basis=='fcff' else Decimal(0)); low=Decimal('-.9'); high=Decimal(1)
                    if target<calc(low,d,t,years)[3] or target>calc(high,d,t,years)[3]: result['implied_growth']={'status':'out_of_range','value':None}
                    else:
                        for _ in range(200):
                            mid=(low+high)/2
                            if calc(mid,d,t,years)[3]<target: low=mid
                            else: high=mid
                        result['implied_growth']={'status':'solved','value':_fmt((low+high)/2)}
                output.append(result)
        return {'entity_id':entity_id,'currency':f.currency,'base_fact':f.model_dump(mode='json'),'source':source.model_dump(mode='json'),'shares_outstanding':str(shares),'net_debt':str(debt),'cash_flow_basis':cash_flow_basis,'ocf_proxy':ocf_proxy,'scenarios':output,'warnings':['Cash flow basis, shares and net debt are caller assertions, not verified.','Scenarios are assumptions, not forecasts.']+(['Operating cash flow is an unadjusted proxy; capital expenditure is not deducted, so this is not a true free cash flow valuation.'] if f.metric=='operating_cash_flow' else [])}

    def record_guidance(self,owner,entity_id,metric,period_start,period_end,lower,upper,kind,scale,currency,basis,source,statement,as_of):
        owner=text(owner,'owner'); entity_id=text(entity_id,'entity_id'); metric=text(metric,'metric'); statement=text(statement,'statement',2000); time=cutoff(as_of)
        start=date.fromisoformat(period_start); end=date.fromisoformat(period_end)
        if end<start: raise ValueError('invalid guidance period')
        lo=number(lower,'lower'); hi=number(upper,'upper')
        if lo>hi: raise ValueError('lower must not exceed upper')
        if not isinstance(source,dict) or set(source)!={'snapshot','locator'}: raise ValueError('source requires snapshot and locator')
        locator=text(source['locator'],'locator',2000); snapshot=SourceSnapshot.model_validate(source['snapshot'])
        if snapshot.published_at is None or snapshot.published_at>time: raise ValueError('source publication must be known by as_of')
        if basis not in ('consolidated','standalone','not_applicable'): raise ValueError('invalid basis')
        # The fact contract checks scale, kind, currency, and range units.
        FinancialFact(id='guidance-validation',entity_id=entity_id,metric=metric,value=str(lo),scale=scale,kind=kind,currency=currency,raw_value=str(lo),raw_unit='guidance',period_start=start,period_end=end,period_type='duration',basis=basis,available_at=snapshot.published_at,source_id=snapshot.id,source_locator=locator)
        data={'entity_id':entity_id,'metric':metric,'period_start':start.isoformat(),'period_end':end.isoformat(),'lower':str(lo),'upper':str(hi),'kind':kind,'scale':scale,'currency':currency,'basis':basis,'source':{'snapshot':snapshot.model_dump(mode='json'),'locator':locator},'statement':statement,'as_of':time.isoformat()}
        payload=json.dumps(data,sort_keys=True,separators=(',',':')); identity=hashlib.sha256(payload.encode()).hexdigest()
        with self.store._connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS research_guidance (owner TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(owner,id))')
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM research_guidance WHERE owner=? AND id=?',(owner,identity)).fetchone()
            if old:
                if hashlib.sha256(old['payload'].encode()).hexdigest()!=identity: raise ValueError('stored guidance is invalid')
                return {'guidance':{'id':identity,**json.loads(old['payload']),'created_at':old['created_at']},'duplicate':True}
            if db.execute('SELECT count(*) FROM research_guidance WHERE owner=?',(owner,)).fetchone()[0]>=1000: raise ValueError('guidance limit reached')
            created=datetime.now(timezone.utc).isoformat()
            db.execute('INSERT INTO research_guidance VALUES (?,?,?,?)',(owner,identity,payload,created))
        return {'guidance':{'id':identity,**data,'created_at':created},'duplicate':False}

    def review_guidance(self,owner,entity_id,as_of):
        owner=text(owner,'owner'); entity_id=text(entity_id,'entity_id'); time=cutoff(as_of)
        with self.store._connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS research_guidance (owner TEXT NOT NULL,id TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(owner,id))')
            rows=db.execute('SELECT * FROM research_guidance WHERE owner=? ORDER BY created_at,id',(owner,)).fetchall()
        entries=[]
        for row in rows:
            data=json.loads(row['payload'])
            if hashlib.sha256(row['payload'].encode()).hexdigest()!=row['id']: raise ValueError('stored guidance is invalid')
            if data['entity_id']!=entity_id or cutoff(data['as_of'])>time: continue
            result={'guidance':{'id':row['id'],**data,'created_at':row['created_at']},'status':'unknown','actual':None,'reason':None}
            if date.fromisoformat(data['period_end'])>time.date(): result['status']='not_due'
            else:
                try:
                    duration=(date.fromisoformat(data['period_end'])-date.fromisoformat(data['period_start'])).days+1
                    period='annual' if duration in (365,366,364,371) else ('quarterly' if 89<=duration<=98 else None)
                    if not period: raise InsufficientEvidence('unsupported guidance period')
                    actual=self.financials.select(owner,entity_id,data['metric'],as_of,period,data['basis'],data['currency'],period_end=data['period_end'])
                    fact=actual['fact']
                    if fact['period_start']!=data['period_start'] or fact['kind']!=data['kind'] or fact['currency']!=data['currency']: raise InsufficientEvidence('actual period or units do not match guidance')
                    val=Decimal(actual['normalized_value']); scale=SCALE_FACTORS[data['scale']]
                    with localcontext() as ctx:
                        ctx.prec=80
                        result['status']='met' if Decimal(data['lower'])*scale<=val<=Decimal(data['upper'])*scale else 'missed'
                    result['actual']=actual
                except InsufficientEvidence as exc: result['reason']=str(exc)
            entries.append(result)
        return {'entries':entries,'warnings':['Guidance statements are caller-selected and management identity is not verified.']}
