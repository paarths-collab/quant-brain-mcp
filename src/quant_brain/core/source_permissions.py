"""Operator source permissions; URL validation alone never grants data rights."""
import os
from urllib.parse import urlsplit
from quant_brain.core.financial_facts import ProviderAuthFailed


class SourcePermissionRequired(ProviderAuthFailed):
    code = 'source_permission_required'


def check_fetch_permission(url):
    host = (urlsplit(url).hostname or '').lower()
    if any(host == d or host.endswith('.' + d) for d in ('nseindia.com', 'bseindia.com')):
        if os.getenv('QUANT_EXCHANGE_FETCH_ENABLED') != '1':
            raise SourcePermissionRequired(
                'Automated exchange retrieval is disabled. Upload a lawfully obtained report, '
                'or have the operator configure QUANT_EXCHANGE_FETCH_ENABLED=1 only when '
                'separate permission permits this use. This setting does not grant permission.')
