"""Local evidence/calculation view; renders source content as escaped text."""
import json
import os
import streamlit as st

from quant_brain.core.web_research import ResearchWorkspace


def render():
    st.title('Research evidence & calculations')
    st.caption('Inspect saved source snapshots, financial inputs and actual workspace activity.')
    workspace = ResearchWorkspace()
    owner = os.getenv('QUANT_STDIO_OWNER', 'local-research')
    st.caption('Uses the configured local research database and owner; no network request runs on page load.')
    run_id = st.text_input('Research run ID', key='inspector_run_id')
    if not run_id:
        st.info('Use create_research_run in your MCP client, then paste its run ID here.')
        return
    try:
        run = workspace.inspect(owner, run_id)
    except Exception:
        st.error('Run unavailable for the configured owner. Check the run ID and local database.')
        return
    st.subheader(run['question'])
    st.caption(f"Created {run['created_at']} · Method {run['method_version']}")
    st.warning('Source text and extracted figures need review. Citations alone do not verify correctness.')
    evidence, calculations, activity = st.tabs(['Evidence', 'Calculations & facts', 'Activity & limits'])
    with evidence:
        if not run['evidence']:
            st.info('No source snapshots recorded.')
        for index, source in enumerate(run['evidence']):
            with st.expander(f"Source {index + 1} · {source['status']} · {source['url']}"):
                st.json({k: v for k, v in source.items() if k not in {'text', 'passages'}})
                if source.get('stale'):
                    st.warning('Cached snapshot: live retrieval failed. Original retrieval time is preserved.')
                st.text(source.get('text') or 'No extractable text available.')
                if source.get('passages'):
                    st.dataframe(source['passages'], hide_index=True)
    with calculations:
        if not run['calculations']:
            st.info('Attach owned fact and calculation IDs with attach_research_evidence.')
        for attached in run['calculations']:
            st.caption(attached['warning'])
            for fact in attached['facts']:
                st.json(fact)
            for item in attached['calculations']:
                st.code(item['formula'], language=None)
                st.json(item['calculation'])
                st.json(item['evidence'])
                st.caption(item['warning'])
    with activity:
        st.caption(run['activity_scope'])
        st.dataframe([{'operation': e['operation'], 'recorded_at': e['recorded_at'],
                       'status': e['result'].get('status', 'recorded')} for e in run['activity']], hide_index=True)
        for limit in run['limits']:
            st.text(limit)
    st.download_button('Export research evidence JSON', json.dumps(run, indent=2),
                       file_name=f"research-{run['run_id']}.json", mime='application/json')
