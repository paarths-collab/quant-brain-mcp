"""Local, single-user research workbench. Run Streamlit on loopback only."""
import base64
import json
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import streamlit as st
from quant_brain.core.dashboard_inputs import is_loopback_address, normalized_amount, threshold_unit
from quant_brain.core.financial_facts import SCALE_FACTORS
from quant_brain.core.thesis_service import _time
from quant_brain.core.fact_store import FactStore
from quant_brain.core.fact_service import FactService
from quant_brain.core.financial_facts import FinancialFact
from quant_brain.core.company_financials import CompanyFinancials, period_class
from quant_brain.core.research_analytics import ResearchAnalytics
from quant_brain.core.thesis_service import ThesisService
from quant_brain.core.company_universe import CompanyUniverse

st.set_page_config(page_title='Company research', layout='wide')
if not is_loopback_address(st.get_option('server.address')):
    st.error('This single-user dashboard requires a loopback bind. Restart with --server.address 127.0.0.1.')
    st.stop()
OWNER = 'local-research'
DB = str(FactStore().path)
st.title('Quant Brain · Company research')
st.caption('Local single-user research • Run this app on loopback only. Research inputs may be unverified.')
store = FactStore(DB)
analytics = ResearchAnalytics(DB)
theses = ThesisService(DB)


def run(action):
    try:
        return action()
    except Exception:
        st.error('Could not complete this action. Check the inputs, dates, evidence and units, then try again.')
        return None


def label(f):
    return f'{f.metric} | {f.period_start}–{f.period_end} | {f.kind} {f.currency or ""} {f.scale} | {f.basis} | {f.id}'


def shown(value):
    if value is None:
        return 'Not available'
    number = Decimal(str(value))
    result = format(number, ',.4f').rstrip('0').rstrip('.')
    if number and Decimal(result.replace(',', '')) == 0:
        return format(number, '.4g')
    return result


def shown_unit(unit):
    return (unit or '').removesuffix(' ones').replace('percent', '%')


def unit(f):
    return {'monetary': f"{f.get('currency')} ones", 'per_share': f"{f.get('currency')}/share", 'percent': 'percentage points', 'ratio': 'ratio', 'count': 'count'}.get(f.get('kind'), f.get('kind', ''))


def show_warnings(result):
    for warning in result.get('warnings', []):
        st.warning(warning)
    if result.get('warning'): st.warning(result['warning'])


def show_result(key):
    result = st.session_state.get(key)
    if result:
        show_warnings(result)
        with st.expander('Evidence and details'):
            st.json(result)

with st.sidebar:
    st.header('Research workspace')
    if '_next_research_as_of' in st.session_state:
        st.session_state['research_as_of']=st.session_state.pop('_next_research_as_of')
    if 'research_as_of' not in st.session_state:
        st.session_state['research_as_of'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    as_of = st.text_input('As of (timezone required)', key='research_as_of')
    try:
        _time(as_of)
    except ValueError:
        st.error('Enter a valid as-of timestamp with a timezone, no later than now (for example 2025-03-01T00:00:00Z).')
        st.stop()
    if st.button('Load synthetic example'):
        def demo():
            from quant_brain.core.research_demo import load_research_demo
            return load_research_demo(DB, OWNER)
        result = run(demo)
        if result:
            st.session_state['synthetic_example'] = True
            st.success('Synthetic example loaded.')
    facts = run(lambda: store.list_facts(OWNER))
    if facts is None: st.stop()
    company_query=st.text_input('Company search',value='')
    catalog=run(lambda: CompanyUniverse(DB).search(OWNER,query=company_query,limit=100,as_of=as_of))
    if catalog is None: st.stop()
    entity_ids = sorted({f.entity_id for f in facts if company_query.casefold() in f.entity_id.casefold()} | {c['entity_id'] for c in catalog['issuers']})
    entity = st.selectbox('Company', entity_ids) if entity_ids else None
    catalog_name=next((c['entity_name'] for c in catalog['issuers'] if c['entity_id']==entity),'')
    research_basis = st.selectbox('Reporting basis', ['consolidated', 'standalone', 'not_applicable'])
    currencies = sorted({f.currency for f in facts if f.entity_id == entity and f.currency})
    currency_options = currencies + ['All currencies']
    selected_currency = st.selectbox('Research currency', currency_options, index=currencies.index('USD') if 'USD' in currencies else 0)
    research_currency = None if selected_currency == 'All currencies' else selected_currency
    st.caption(f"Registered issuers: {catalog['coverage_count']} · With usable facts: {catalog['stored_facts_ready_count']}. Search shows up to 100 catalog matches.")

if any((store.get_snapshot(OWNER, f.source_id) and store.get_snapshot(OWNER, f.source_id).provider == 'synthetic_example') for f in facts if f.entity_id==entity):
    st.warning('Synthetic example data is loaded. It is illustrative and is not live company information.')
if not entity:
    st.info('Load the synthetic example or import a fact bundle to begin.')

financials, filings, thesis_tab, screen_tab, valuation_tab, guidance_tab = st.tabs(['Financials', 'Filings & updates', 'Thesis Watch', 'Screen & compare', 'Valuation', 'Guidance'])
if st.session_state.get('_selected_entity') != entity:
    for key in ('screen_result', 'peer_result', 'valuation_result', 'thesis_result', 'guidance_result'):
        st.session_state.pop(key, None)
    st.session_state['_selected_entity'] = entity
company_facts = [f for f in facts if f.entity_id == entity]
with financials:
    if entity:
        result = run(lambda: CompanyFinancials(DB).get_company_financials(OWNER, entity, as_of, basis=research_basis, currency=research_currency))
        if result:
            st.subheader(entity)
            rows = []
            for v in result['rows']:
                f, s = v['fact'], v['snapshot']
                rows.append({'Metric': f['metric'], 'Period type': period_class(FinancialFact.model_validate(f)), 'Period': f"{f['period_start']} – {f['period_end']}", 'Value': v['normalized_value'], 'Unit': unit(f), 'Basis': f['basis'], 'Available': f['available_at'], 'Source': s.get('url') or s.get('provider'), 'Locator': f['source_locator']})
            st.dataframe(rows, hide_index=True)
            if result['ttm']:
                st.subheader('Trailing twelve months')
                st.dataframe([{'Metric': x['fact']['metric'], 'Period': x['fact']['period_start'] + ' – ' + x['fact']['period_end'], 'Value': x['normalized_value'], 'Unit': unit(x['fact']), 'Source': x['snapshot'].get('url') or x['snapshot'].get('provider'), 'Evidence': ', '.join(x.get('source_fact_ids', []))} for x in result['ttm']], hide_index=True)
            show_warnings(result)
            with st.expander('Comparisons and source evidence'):
                st.json(result)

with filings:
    st.subheader('Import research evidence')
    bundle = st.file_uploader('Fact bundle (JSON)', type=['json'])
    if st.button('Import fact bundle') and bundle:
        def import_bundle():
            if bundle.size > 2_000_000: raise ValueError('bundle too large')
            data = json.loads(bundle.getvalue())
            if set(data) != {'facts'} or not isinstance(data['facts'], list) or len(data['facts']) > 500: raise ValueError('invalid bundle')
            service = FactService(store)
            for item in data['facts']:
                service.record_fact(OWNER, item['fact'], item['snapshot'])
            return len(data['facts'])
        count = run(import_bundle)
        if count is not None: st.success(f'Imported {count} facts. Refresh to select a company.')
    st.download_button('Download fact bundle template', json.dumps({'facts': [{'fact': {}, 'snapshot': {}}]}, indent=2), 'facts-template.json')
    with st.form('filing_upload'):
        upload = st.file_uploader('Filing PDF, SEC JSON or Indian XBRL', type=['pdf', 'json','xml'])
        market = st.selectbox('Market', ['US', 'IN'])
        filing_id = st.text_input('Filing entity ID', value=entity or '')
        name = st.text_input('Company name',value=catalog_name)
        source_url = st.text_input('Source URL')
        available = st.text_input('Available at (timezone required)', value=as_of)
        basis = st.selectbox('Filing basis', ['consolidated', 'standalone'])
        currency_hint = st.selectbox('Confirm currency from report (optional)', [None, 'INR', 'USD'], format_func=lambda x: x or 'Read from document')
        submit = st.form_submit_button('Import filing')
    if submit and upload:
        def ingest():
            from quant_brain.core.filing_monitor import FilingMonitor
            if upload.size > 10_000_000: raise ValueError('filing too large')
            doc = {'market': market, 'entity_id': filing_id, 'entity_name': name, 'content_base64': base64.b64encode(upload.getvalue()).decode(), 'source_url': source_url or None, 'available_at': available, 'basis': basis, 'currency_hint': currency_hint}
            return FilingMonitor(DB).ingest_company_filings(OWNER, [doc], as_of)
        result = run(ingest)
        if result: st.session_state['filing_result'] = result; st.success('Filing processed.')
    with st.expander('Configure official report sources'):
        st.caption('Add up to four dated company reports. New report URLs need a configuration update. Changed document bytes require revised publication metadata.')
        sources_json = st.text_area('Official report sources (JSON list)', value='[]', help='Each entry needs url, market, entity_id, entity_name, available_at, expected_period_end; optional accession, basis, pages and visually confirmed currency_hint.')
        if entity and st.button('Save official report sources'):
            from quant_brain.core.filing_monitor import FilingMonitor
            result = run(lambda: FilingMonitor(DB).configure_filing_sources(OWNER, entity, json.loads(sources_json)))
            if result: st.session_state['filing_result'] = result; st.success('Report sources saved.')
    with st.expander('Automatic report discovery'):
        st.caption('New URLs can be found in a reviewed official RSS or Atom feed. The report itself must still pass identity, period and unit checks.')
        with st.form('feed_configuration'):
            feed_entity=st.text_input('Discovery issuer ID',value=entity or '')
            feed_name=st.text_input('Discovery company name',value=catalog_name)
            feed_market=st.selectbox('Discovery market',['IN','US'],index=1 if entity and entity.startswith('US:') else 0)
            feed_url=st.text_input('Official RSS or Atom URL',value='',help='Provide a reviewed source whose terms permit automated retrieval.')
            feed_zone=st.text_input('Feed timezone for dates without an offset',value='Asia/Kolkata')
            feed_basis=st.selectbox('Discovery reporting basis',['consolidated','standalone'])
            feed_enabled=st.checkbox('Enable this discovery feed',value=True)
            configure_feed=st.form_submit_button('Save discovery feed')
        if configure_feed:
            from quant_brain.core.filing_monitor import FilingMonitor
            result=run(lambda:FilingMonitor(DB).configure_filing_feed(OWNER,feed_entity,feed_name,feed_market,feed_url,
                       basis=feed_basis,feed_timezone=feed_zone or None,enabled=feed_enabled))
            if result:
                st.session_state['filing_result']=result
                st.rerun()
    live_refresh=st.checkbox('Refresh filings available now',value=True,help='Updates the evidence cutoff after live discovery. Uncheck to preserve the historical cutoff.')
    allow_cache = st.checkbox('Allow previously accepted saved copies during an outage', value=False)
    if entity and st.button('Sync configured filing sources'):
        def sync():
            from quant_brain.core.filing_monitor import FilingMonitor
            return FilingMonitor(DB).sync_company_filings(OWNER, entity, None if live_refresh else as_of, allow_cached=allow_cache)
        result = run(sync)
        if result:
            st.session_state['filing_result'] = result
            if live_refresh:
                st.session_state['_next_research_as_of']=result['source_check']['as_of']
            status = result['source_check']['status']
            if status in {'live_checked','checked_no_updates'}: st.success('Configured sources checked. Review reported periods and coverage.')
            else: st.warning(f'Source check: {status}. Some live sources are unavailable; inspect the evidence below.')
            if live_refresh: st.rerun()
    if entity and st.button('Show source health and reported periods'):
        from quant_brain.core.filing_monitor import FilingMonitor
        result = run(lambda: FilingMonitor(DB).get_filing_source_status(OWNER, entity))
        if result: st.session_state['filing_result'] = result
    st.caption('US SEC discovery needs a CIK and local SEC identification. Indian issuers can use reviewed report links or RSS/Atom discovery. Cached checks do not create facts or thesis checkpoints.')
    with st.expander('PDF repair and OCR review'):
        st.caption('Optional local tools retain originals. OCR text requires review before recording financial facts. Decrypt password-protected documents locally with scripts/ops/preprocess_pdf.py --decrypt; passwords do not go through a model.')
        processing_upload=st.file_uploader('PDF to preprocess',type=['pdf'])
        repair_pdf=st.checkbox('Rewrite or repair this PDF',value=False)
        ocr_pdf=st.checkbox('Recognize scanned text for review',value=False)
        selected_pages=st.text_input('OCR page numbers (comma separated, optional)')
        if entity and st.button('Process PDF for review') and processing_upload:
            def preprocess():
                from quant_brain.core.filing_documents import FilingDocuments
                if processing_upload.size>10_000_000: raise ValueError('PDF is too large for dashboard processing; use the bounded local CLI')
                pages=[int(p.strip()) for p in selected_pages.split(',')] if selected_pages.strip() else None
                return FilingDocuments(DB).preprocess_filing(OWNER,entity,base64.b64encode(processing_upload.getvalue()).decode(),repair_pdf,ocr_pdf,pages)
            result=run(preprocess)
            if result:
                st.session_state['filing_result']=result
                if result['status']=='needs_action': st.warning(result['reason'])
                else: st.info('Processing completed. Review the original, derived document and OCR candidates before recording financial facts.')
    if st.button('Show database and worker health'):
        from quant_brain.core.selfhost_status import SelfhostStatus
        result=run(lambda:SelfhostStatus(DB).get_system_status(OWNER))
        if result: st.session_state['filing_result']=result
    show_result('filing_result')

with thesis_tab:
    if entity and company_facts:
        st.subheader('Register a thesis')
        with st.container(border=True):
            title = st.text_input('Thesis title')
            hypothesis = st.text_area('Hypothesis')
            baseline = st.selectbox('Baseline fact', company_facts, format_func=label)
            measure = st.selectbox('Measure', ['value', 'pct_change', 'difference'])
            operator = st.selectbox('Threshold direction', ['gte', 'lte'])
            threshold = st.text_input('Threshold', '0')
            scales = list(SCALE_FACTORS) if measure != 'pct_change' and baseline.kind in ('monetary', 'count') else ['ones']
            threshold_scale = st.selectbox('Threshold scale', scales, index=scales.index(baseline.scale) if baseline.scale in scales else 0,
                                           key='threshold_scale_' + baseline.id + '_' + measure)
            normalized_threshold = run(lambda: normalized_amount(threshold, threshold_scale))
            if normalized_threshold is not None:
                st.caption(f'Rule compares against {shown(normalized_threshold)} {threshold_unit(baseline, measure)}. Entered as {threshold} {threshold_scale}.')
            create = st.button('Register thesis', disabled=normalized_threshold is None)
        if create:
            rule = {'id': 'assumption-1', 'label': baseline.metric, 'baseline_fact_id': baseline.id, 'measure': measure, 'operator': operator, 'threshold': normalized_threshold}
            result = run(lambda: theses.create_thesis(OWNER, entity, title, hypothesis, [rule], as_of))
            if result: st.success('Thesis registered.')
        available_theses = [t for t in theses.list_theses(OWNER, 100)['theses'] if t['entity_id'] == entity]
        if available_theses:
            chosen = st.selectbox('Thesis', available_theses, format_func=lambda t: t['title'] + ' | ' + t['id'])
            state = run(lambda: theses.get_thesis(OWNER, chosen['id']))
            if state:
                observations = []
                for rule in state['thesis']['assumptions']:
                    baseline_fact = next((b for b in company_facts if b.id == rule['baseline_fact_id']), None)
                    choices = [f for f in company_facts if baseline_fact and f.metric == baseline_fact.metric and period_class(f) == period_class(baseline_fact) and f.basis == baseline_fact.basis and f.currency == baseline_fact.currency and f.kind == baseline_fact.kind and f.period_end > baseline_fact.period_end]
                    if choices:
                        selected = st.selectbox('Observation for ' + rule['label'], sorted(choices, key=lambda f: f.period_end, reverse=True), format_func=label, key='obs_'+rule['id'])
                        observations.append({'assumption_id': rule['id'], 'fact_id': selected.id})
                if st.button('Evaluate thesis'):
                    result = run(lambda: theses.evaluate_thesis(OWNER, chosen['id'], observations, as_of))
                    if result: st.session_state['thesis_result'] = result
                if state['latest']: st.write('Latest rule evaluation:', {'holding': 'All selected rules met', 'breached': 'A selected threshold was crossed', 'incomplete': 'Insufficient evidence'}.get(state['latest']['report']['status'], 'Review evidence'))
                if st.button('Watch thesis for filings'):
                    def watch():
                        from quant_brain.core.filing_monitor import FilingMonitor
                        return FilingMonitor(DB).watch_company_filings(OWNER, entity, chosen['id'])
                    if run(watch): st.success('Filing watch registered.')
                if st.button('Poll filing watches'):
                    def poll():
                        from quant_brain.core.filing_monitor import FilingMonitor
                        return FilingMonitor(DB).poll_filing_watches(OWNER, as_of)
                    result = run(poll)
                    if result: st.session_state['filing_result'] = result; st.success('Watches checked.')
                if st.button('Show filing watches'):
                    def list_watches():
                        from quant_brain.core.filing_monitor import FilingMonitor
                        return FilingMonitor(DB).list_filing_watches(OWNER)
                    result = run(list_watches)
                    if result is not None: st.session_state['watch_result'] = result
                watches = st.session_state.get('watch_result')
                if watches is not None:
                    st.dataframe(watches['watches'], hide_index=True)
                    st.caption('Watches require a running polling worker or an explicit poll.')
                show_result('thesis_result')

with screen_tab:
    with st.expander('Find listed companies'):
        listing_market=st.selectbox('Official directory market',['IN','US'])
        if listing_market == 'IN': st.caption('Exchange automation requires operator-confirmed source permission. Use uploaded filings or the local catalog when permission is unavailable.')
        listing_query=st.text_input('Listing name or symbol')
        refresh_directory=st.checkbox('Refresh official directory',value=False)
        if st.button('Search official listings'):
            from quant_brain.core.company_universe import CompanyUniverse
            result=run(lambda:CompanyUniverse(DB).lookup_listed_companies(OWNER,listing_market,listing_query,limit=100,refresh=refresh_directory))
            if result: st.session_state['directory_result']=result
        directory=st.session_state.get('directory_result')
        if directory:
            show_warnings(directory)
            st.caption(f"Listing matches: {directory['total_matches']} · Source status: {directory['status']}. Listing metadata does not establish financial coverage.")
            st.dataframe(directory['issuers'],hide_index=True)
            choices={c['entity_id']:c for c in directory['issuers']}
            chosen=st.multiselect('Add listed issuers to this research catalog',list(choices))
            if chosen and st.button('Register selected issuers'):
                records=[{k:choices[e][k] for k in ('entity_id','entity_name','market')} for e in chosen]
                result=run(lambda:CompanyUniverse(DB).register_many(OWNER,records))
                if result: st.rerun()
    if entity_ids:
        selected = st.multiselect('Companies to screen', entity_ids, default=entity_ids[:25])
        metric = st.selectbox('Screen metric', ['revenue', 'net_margin', 'operating_margin', 'cash_conversion', 'revenue_growth_yoy', 'debt_to_equity', 'liabilities_to_equity'])
        op = st.selectbox('Screen direction', ['gte', 'lte'], format_func=lambda value: 'At least' if value == 'gte' else 'At most')
        screen_period = st.selectbox('Screen period', ['annual', 'quarterly', 'ttm', 'instant'])
        threshold = st.text_input('Screen threshold', '0')
        with st.expander('Advanced rules JSON'):
            rules_json = st.text_area('Rules JSON (optional)', placeholder='Leave empty to use the threshold above')
            st.download_button('Download rules template', json.dumps([{'id':'rule-1','metric':'revenue','operator':'gte','threshold':'0','period':'annual'}], indent=2), 'screen-rules.json')
        if st.button('Run screen'):
            result = run(lambda: analytics.screen_companies(OWNER, selected, json.loads(rules_json) if rules_json.strip() else [{'id':'rule-1','metric':metric,'operator':op,'threshold':threshold,'period':screen_period,'basis':research_basis,'currency':research_currency}], as_of))
            if result: st.session_state['screen_result'] = result
        result = st.session_state.get('screen_result')
        if result:
            st.dataframe([{'Company': c['entity_id'], 'Status': c['status'], 'Criteria': ', '.join(f"{r['metric']}: {r['status']} ({shown(r['value']) if r.get('value') is not None else r.get('reason')})" for r in c['criteria'])} for c in result['companies']], hide_index=True)
            show_result('screen_result')
        metrics = st.multiselect('Peer metrics', ['revenue', 'net_margin', 'operating_margin', 'cash_conversion', 'revenue_growth_yoy', 'debt_to_equity', 'liabilities_to_equity'], default=['revenue', 'net_margin'])
        if st.button('Compare peers'):
            result = run(lambda: analytics.compare_peers(OWNER, selected, metrics, as_of, period=screen_period, basis=research_basis, currency=research_currency))
            if result: st.session_state['peer_result'] = result
        result = st.session_state.get('peer_result')
        if result:
            st.dataframe([{'Company': r['entity_id'], **{m['metric']: f"{shown(m.get('value'))} {shown_unit(m.get('unit'))}" if m['status']=='available' else 'Unknown' for m in r['metrics']}} for r in result['rows']], hide_index=True)
            st.caption('Figures are rounded for display. Exact values, units and source inputs remain in the evidence.')
            show_result('peer_result')

with valuation_tab:
    eligible = [f for f in company_facts if f.metric in ('free_cash_flow','operating_cash_flow') and f.kind == 'monetary' and f.value is not None and period_class(f) in ('annual','ttm')]
    if eligible:
        with st.container(border=True):
            base = st.selectbox('Base cash flow', sorted(eligible, key=lambda f: f.period_end, reverse=True), format_func=label)
            cash_basis = st.selectbox('Cash flow basis', ['fcff', 'fcfe'], format_func=lambda x: 'Cash flow to firm (FCFF)' if x == 'fcff' else 'Cash flow to equity (FCFE)')
            st.caption('Choose the basis matching the source. FCFF subtracts net debt; FCFE is already equity cash flow.')
            ocf_proxy = st.checkbox('Use operating cash flow as an unadjusted proxy (capital expenditure is not deducted)')
            shares = st.text_input('Shares outstanding (count)', '1000000')
            shares_scale = st.selectbox('Shares scale', list(SCALE_FACTORS), key='valuation_shares_scale')
            money_scale = st.selectbox('Net debt and market cap scale', list(SCALE_FACTORS), index=list(SCALE_FACTORS).index(base.scale), key='valuation_money_scale')
            debt = st.text_input(f'Net debt ({base.currency}, selected scale)', '0')
            market_cap = st.text_input(f'Market cap ({base.currency}, selected scale; optional)')
            normalized_shares = run(lambda: normalized_amount(shares, shares_scale))
            normalized_debt = run(lambda: normalized_amount(debt, money_scale))
            normalized_cap = run(lambda: normalized_amount(market_cap, money_scale)) if market_cap.strip() else None
            if normalized_shares is not None and normalized_debt is not None:
                st.caption(f'Engine inputs: {shown(normalized_shares)} shares; net debt {shown(normalized_debt)} {base.currency} ones; market cap {shown(normalized_cap)} {base.currency} ones.')
            growth = st.text_input('Annual growth rate (decimal)', '0.05')
            downside = st.text_input('Downside annual growth (decimal)', '0.02')
            upside = st.text_input('Upside annual growth (decimal)', '0.08')
            discount = st.text_input('Discount rate (decimal)', '0.10')
            terminal = st.text_input('Terminal growth rate (decimal)', '0.02')
            years = st.number_input('Projection years', min_value=1, max_value=20, value=5)
            calculate = st.button('Calculate valuation', disabled=normalized_shares is None or normalized_debt is None or bool(market_cap.strip() and normalized_cap is None))
        if calculate:
            scenarios = [{'name': name, 'growth_rate': rate, 'discount_rate': discount, 'terminal_growth': terminal, 'years': years} for name, rate in [('Downside', downside), ('Base case', growth), ('Upside', upside)]]
            result = run(lambda: analytics.valuation_scenarios(OWNER, entity, base.id, normalized_shares, normalized_debt, scenarios, as_of, normalized_cap, cash_flow_basis=cash_basis, ocf_proxy=ocf_proxy))
            if result: st.session_state['valuation_result'] = result
        result = st.session_state.get('valuation_result')
        if result:
            st.caption('Scenario outputs reflect your assumptions, not forecasts or price targets. Monetary values are in currency ones.')
            st.dataframe([{'Scenario': s['name'], 'Enterprise value': shown(s['enterprise_value']), 'Equity value': shown(s['equity_value']), 'Scenario equity value per share': shown(s['per_share'])} for s in result['scenarios']], hide_index=True)
            show_result('valuation_result')
    elif entity: st.info('An available annual or TTM cash flow fact is needed for valuation.')

with guidance_tab:
    if entity:
        with st.form('guidance_form'):
            metric = st.text_input('Guidance metric', 'revenue')
            start = st.text_input('Period start (YYYY-MM-DD)')
            end = st.text_input('Period end (YYYY-MM-DD)')
            lower = st.text_input('Lower bound')
            upper = st.text_input('Upper bound')
            currency = st.text_input('Currency', 'USD')
            scale = st.selectbox('Scale', ['ones','thousand','lakh','million','crore','billion'])
            basis = st.selectbox('Guidance basis', ['consolidated','standalone'])
            url = st.text_input('Guidance source URL')
            locator = st.text_input('Source locator')
            statement = st.text_area('Guidance excerpt')
            published = st.text_input('Published at (timezone required)', value=as_of)
            record = st.form_submit_button('Record guidance')
        if record:
            source = {'snapshot': {'id': str(uuid.uuid4()), 'url': url, 'retrieved_at': datetime.now(timezone.utc).isoformat(), 'published_at': published}, 'locator': locator}
            result = run(lambda: analytics.record_guidance(OWNER, entity, metric, start, end, lower, upper, 'monetary', scale, currency, basis, source, statement, as_of))
            if result: st.success('Guidance recorded.')
        if st.button('Review guidance'):
            result = run(lambda: analytics.review_guidance(OWNER, entity, as_of))
            if result: st.session_state['guidance_result'] = result
        result = st.session_state.get('guidance_result')
        if result:
            st.dataframe([{'Metric': e['guidance']['metric'], 'Period end': e['guidance']['period_end'], 'Status': e['status'], 'Reason': e['reason']} for e in result['entries']], hide_index=True)
            show_result('guidance_result')
