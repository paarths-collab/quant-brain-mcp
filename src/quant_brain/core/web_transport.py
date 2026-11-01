"""Bounded, credential-free public HTTPS reads with pinned DNS and redirect checks."""
from __future__ import annotations

import ipaddress
import os
import time
from urllib.parse import urljoin, urlsplit

from quant_brain.core.research_evidence import _PinnedHTTPS, public_addresses
from quant_brain.core.source_permissions import check_fetch_permission

MAX_BYTES = 2 * 1024 * 1024


class WebSourceError(ValueError):
    def __init__(self, code, *, retryable=False, http_status=None):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.http_status = http_status


def public_url(url):
    try:
        u = urlsplit(url)
        try:
            if not ipaddress.ip_address(u.hostname).is_global:
                return False
        except ValueError:
            pass
        if u.hostname == 'localhost' or (u.hostname or '').endswith('.local'):
            return False
        return (isinstance(url, str) and len(url) <= 2048 and u.scheme == 'https'
                and bool(u.hostname) and u.port in (None, 443) and not u.username
                and not u.password and not any(ord(c) < 32 for c in url))
    except (ValueError, TypeError):
        return False


def read_public(url):
    deadline = time.monotonic() + 18
    current = url
    for _ in range(4):
        if not public_url(current):
            raise ValueError('Only public HTTPS sources are supported')
        check_fetch_permission(current)
        u = urlsplit(current)
        addresses = public_addresses(u.hostname)
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('Source deadline exceeded')
        headers = {'User-Agent': 'QuantBrainResearch/1.1', 'Accept-Encoding': 'identity',
                   'Accept': 'text/html,text/plain,application/pdf,application/json'}
        if u.hostname == 'sec.gov' or u.hostname.endswith('.sec.gov'):
            agent = os.getenv('QUANT_SEC_USER_AGENT', '')
            if not 10 <= len(agent) <= 250 or any(c in agent for c in '\r\n'):
                raise ValueError('SEC application/contact configuration required')
            from quant_brain.core.sec_rate_limit import acquire_sec_slot
            acquire_sec_slot(deadline)
            headers['User-Agent'] = agent
        connection = _PinnedHTTPS(u.hostname, addresses[0], left)
        try:
            connection.request('GET', (u.path or '/') + ('?' + u.query if u.query else ''), headers=headers)
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader('Location')
                if not location:
                    raise ValueError('Redirect has no destination')
                current = urljoin(current, location)
                continue
            if response.status in {429, 500, 502, 503, 504}:
                raise WebSourceError('source_rate_limited' if response.status == 429 else 'source_server_error', retryable=True, http_status=response.status)
            if response.status != 200:
                raise WebSourceError('source_access_denied' if response.status in {401,403} else 'source_http_error', http_status=response.status)
            if response.getheader('Content-Encoding', 'identity') != 'identity':
                raise ValueError('Unsupported source encoding')
            length = response.getheader('Content-Length')
            if length and int(length) > MAX_BYTES:
                raise ValueError('Source too large')
            chunks, size = [], 0
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError('Source deadline exceeded')
                if connection.sock:
                    connection.sock.settimeout(left)
                part = response.read1(min(65536, MAX_BYTES + 1 - size))
                if not part:
                    break
                chunks.append(part)
                size += len(part)
                if size > MAX_BYTES:
                    raise ValueError('Source too large')
            return b''.join(chunks), response.getheader('Content-Type', '').lower(), current
        finally:
            connection.close()
    raise ValueError('Too many redirects')
