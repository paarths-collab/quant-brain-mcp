"""Retrieve filing bytes from reviewed official HTTPS hosts, with pinned public DNS."""
from __future__ import annotations

import time
import os
from urllib.parse import urljoin, urlsplit

from quant_brain.core.research_evidence import _PinnedHTTPS, public_addresses
from quant_brain.core.financial_facts import ProviderRateLimited, ProviderUnavailable, ProviderAuthFailed
from quant_brain.core.filing_parser import MAX_BYTES
from quant_brain.core.sec_rate_limit import acquire_sec_slot
from quant_brain.core.source_permissions import check_fetch_permission

HOSTS = frozenset({"sec.gov", "www.sec.gov", "data.sec.gov", "ril.com", "www.ril.com",
    "infosys.com", "www.infosys.com", "tcs.com", "www.tcs.com", "microsoft.com", "www.microsoft.com",
    "apple.com", "www.apple.com", "nseindia.com", "www.nseindia.com", "nsearchives.nseindia.com",
    "archives.nseindia.com", "bseindia.com", "www.bseindia.com", "hcltech.com", "www.hcltech.com",
    "wipro.com", "www.wipro.com", "asianpaints.com", "www.asianpaints.com", "itcportal.com",
    "www.itcportal.com", "microsoft.gcs-web.com"})


def allowed_filing_url(url: str) -> bool:
    try:
        if not isinstance(url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in url):
            return False
        u = urlsplit(url)
        return bool(u.scheme == "https" and u.port in (None,443) and not u.username and not u.password
                    and not u.fragment and not u.query and u.hostname
                    and u.hostname in HOSTS)
    except (TypeError, ValueError):
        return False


def historical_filing_url(url: str) -> bool:
    """Validate retained metadata under the former host policy, without fetching.

    Tightening network policy must not invalidate immutable, hash-checked evidence.
    This predicate is never used to authorize a request or a new archive.
    """
    try:
        if not isinstance(url,str) or any(ord(c)<=32 or ord(c)==127 for c in url): return False
        u=urlsplit(url)
        roots=('sec.gov','ril.com','infosys.com','tcs.com','microsoft.com','apple.com',
               'nseindia.com','bseindia.com','hcltech.com','wipro.com','asianpaints.com','itcportal.com')
        return bool(u.scheme=='https' and u.port in (None,443) and not u.username and not u.password
                    and not u.query and not u.fragment and u.hostname
                    and (u.hostname=='microsoft.gcs-web.com' or any(u.hostname==d or u.hostname.endswith('.'+d) for d in roots)))
    except (TypeError,ValueError): return False


class FilingHTTPError(ProviderUnavailable):
    def __init__(self, status: int, retry_after: str | None = None):
        super().__init__(f"official filing source returned HTTP {status}")
        self.status = status
        self.retry_after = retry_after


class FilingRateLimit(FilingHTTPError, ProviderRateLimited):
    pass


class FilingAuthError(ProviderAuthFailed):
    def __init__(self, status: int):
        super().__init__(f"official filing source denied access (HTTP {status})")
        self.status = status


def fetch_filing(url: str) -> bytes:
    return fetch_filing_result(url)[0]


def fetch_filing_result(url: str, *, deadline: float | None = None, max_bytes: int = MAX_BYTES) -> tuple[bytes, str]:
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_BYTES:
        raise ValueError('invalid source download limit')
    if not allowed_filing_url(url):
        raise ValueError("filing URL must be on a reviewed official HTTPS host, without query, credentials or fragment; upload other documents")
    deadline, current = min(deadline, time.monotonic()+40) if deadline is not None else time.monotonic()+40, url
    try:
        for _ in range(4):
            if not allowed_filing_url(current): raise ValueError("filing redirect left the official host allowlist")
            check_fetch_permission(current)
            u = urlsplit(current)
            if deadline - time.monotonic() <= 3: raise TimeoutError
            addresses = public_addresses(u.hostname)
            left = deadline-time.monotonic()
            if left <= 0: raise TimeoutError
            conn = _PinnedHTTPS(u.hostname, addresses[0], min(left,15))
            try:
                agent = "QuantBrainResearch/1.0"
                if u.hostname == "sec.gov" or u.hostname.endswith(".sec.gov"):
                    configured = os.getenv("QUANT_SEC_USER_AGENT", "")
                    if not 10 <= len(configured) <= 250 or any(c in configured for c in "\r\n"):
                        raise ValueError("Set QUANT_SEC_USER_AGENT to an application name and public contact before SEC retrieval")
                    agent = configured
                    acquire_sec_slot(deadline)
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise ProviderUnavailable("SEC request deadline exceeded")
                    conn.timeout = min(left, 15)
                    if conn.sock:
                        conn.sock.settimeout(conn.timeout)
                conn.request("GET", u.path or "/", headers={"User-Agent": agent, "Accept-Encoding":"identity"})
                response = conn.getresponse()
                if response.status in {301,302,303,307,308}:
                    current = urljoin(current,response.getheader("Location", ""))
                    continue
                if response.status in {401, 403}: raise FilingAuthError(response.status)
                if response.status == 429: raise FilingRateLimit(response.status, response.getheader("Retry-After"))
                if response.status != 200: raise FilingHTTPError(response.status, response.getheader("Retry-After"))
                if response.getheader("Content-Encoding","identity") != "identity": raise ValueError("compressed transfer unsupported")
                declared=response.getheader('Content-Length')
                if declared and int(declared)>max_bytes: raise ValueError('filing exceeds source download limit')
                chunks, size = [], 0
                while True:
                    left=deadline-time.monotonic()
                    if left<=0: raise TimeoutError
                    if conn.sock: conn.sock.settimeout(min(left,15))
                    chunk=response.read1(min(65536,max_bytes+1-size))
                    if not chunk: return b"".join(chunks), current
                    size+=len(chunk)
                    if size>max_bytes: raise ValueError("filing exceeds source download limit")
                    chunks.append(chunk)
            finally:
                conn.close()
        raise ValueError("too many filing redirects")
    except (ProviderUnavailable,ProviderRateLimited,ProviderAuthFailed,ValueError):
        raise
    except Exception as exc:
        raise ProviderUnavailable("official filing retrieval failed; upload a local copy or retry") from exc
