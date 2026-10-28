"""Retrieve filing bytes from reviewed official HTTPS hosts, with pinned public DNS."""
from __future__ import annotations

import time
from urllib.parse import urljoin, urlsplit

from core.research_evidence import _PinnedHTTPS, public_addresses
from core.financial_facts import ProviderRateLimited, ProviderUnavailable
from core.filing_parser import MAX_BYTES

HOSTS = ("sec.gov", "ril.com", "infosys.com", "tcs.com", "microsoft.com", "apple.com", "nseindia.com", "bseindia.com", "hcltech.com", "wipro.com", "asianpaints.com", "itcportal.com")


def allowed_filing_url(url: str) -> bool:
    try:
        u = urlsplit(url)
        return bool(u.scheme == "https" and u.port in (None,443) and not u.username and not u.password
                    and not u.fragment and not u.query and u.hostname
                    and any(u.hostname == d or u.hostname.endswith("."+d) for d in HOSTS))
    except (TypeError, ValueError):
        return False


def fetch_filing(url: str) -> bytes:
    if not allowed_filing_url(url):
        raise ValueError("filing URL must be on a reviewed official HTTPS host, without query, credentials or fragment; upload other documents")
    deadline, current = time.monotonic()+40, url
    try:
        for _ in range(4):
            if not allowed_filing_url(current): raise ValueError("filing redirect left the official host allowlist")
            u = urlsplit(current)
            addresses = public_addresses(u.hostname)
            left = deadline-time.monotonic()
            if left <= 0: raise TimeoutError
            conn = _PinnedHTTPS(u.hostname, addresses[0], min(left,15))
            try:
                conn.request("GET", u.path or "/", headers={"User-Agent":"QuantBrainResearch/1.0", "Accept-Encoding":"identity"})
                response = conn.getresponse()
                if response.status in {301,302,303,307,308}:
                    current = urljoin(current,response.getheader("Location", ""))
                    continue
                if response.status == 429: raise ProviderRateLimited("filing source rate limited the request; retry later")
                if response.status != 200: raise ProviderUnavailable("official filing source did not return a document")
                if response.getheader("Content-Encoding","identity") != "identity": raise ValueError("compressed transfer unsupported")
                chunks, size = [], 0
                while True:
                    left=deadline-time.monotonic()
                    if left<=0: raise TimeoutError
                    if conn.sock: conn.sock.settimeout(min(left,15))
                    chunk=response.read1(min(65536,MAX_BYTES+1-size))
                    if not chunk: return b"".join(chunks)
                    size+=len(chunk)
                    if size>MAX_BYTES: raise ValueError("filing exceeds 40 MiB")
                    chunks.append(chunk)
            finally:
                conn.close()
        raise ValueError("too many filing redirects")
    except (ProviderUnavailable,ProviderRateLimited,ValueError):
        raise
    except Exception as exc:
        raise ProviderUnavailable("official filing retrieval failed; upload a local copy or retry") from exc
