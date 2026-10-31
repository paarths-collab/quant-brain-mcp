"""Synthetic historical report fixture, independent of retired model execution."""
def historical_report():
    return {
        'question': 'Synthetic historical company review', 'tickers': ['EXAMPLE.NS'],
        'created_at': '2026-01-01T10:00:00Z', 'depth': 'quick',
        'summary': 'Synthetic revenue increased', 'outcome': 'supported', 'confidence': 'moderate',
        'claims': [{'id': 'company_c1', 'text': 'Synthetic revenue increased',
                    'evidence_ids': ['company_e1'], 'kind': 'fact'}],
        'evidence': [{'id': 'company_e1', 'url': 'https://example.com/results', 'title': 'Synthetic results',
                      'retrieved_at': '2026-01-01T10:00:00Z', 'source_type': 'company',
                      'excerpt': 'Synthetic revenue increased'}],
        'verified_claim_ids': ['company_c1'], 'assumptions': [], 'warnings': ['Historical model review'],
        'disagreements': [], 'agent_findings': {}, 'invocation_count': 4,
        'verification_basis': 'model_review',
        'run_metadata': {'runtime': {'kind': 'codex', 'model': 'historical-model'}, 'not_checked': ['Source support not independently attested']},
        'claim_states': {'company_c1': {'state': 'model_reviewed_verified', 'reasons': ['Historical reviewer assessment'],
                                      'evidence_retrieval': {'company_e1': 'retrieved'}}},
    }
