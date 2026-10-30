"""Setup diagnostics for the research runtime: four separate checks, never secrets.

Checks: authentication configured, inner MCP reachable, market-data access, and
(optionally) a completed quick research request. Each check runs independently,
so one failure never hides another. Probes are injectable; the real ones are
resolved lazily inside ``default_probes()`` so importing this module does no I/O.

Details are static strings. Exception messages from probes are never copied into
the output, because they can embed configured values.
"""
from __future__ import annotations

import json
import os
import time

OK = "ok"
FAILED = "failed"
SKIPPED = "skipped"

DEFAULT_REQUEST_TIMEOUT = 600.0
_TERMINAL = frozenset({"completed", "failed", "cancelled"})
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_REQUEST_PROMPT = "Setup check: name the NSE listing TCS.NS in one sentence."


class ProbeFailed(Exception):
    """A probe failure with a stable code. Its message is never printed."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _check(name, status, code, detail):
    return {"name": name, "status": status, "code": code, "detail": detail}


# Exact job error strings that may be shown. Anything else is replaced by a static
# summary, so provider or runtime text can never reach the diagnostic output.
_SAFE_JOB_ERRORS = frozenset({
    # core/research_service.py
    "Research runtime configuration is invalid; check the server configuration",
    "Research time budget exceeded. Try quick mode or fewer companies.",
    "Research failed: provider, tool, or evidence validation error. Check local runtime setup and retry.",
    "Diagnostic job did not finish within the time limit",
    # core/research_runtime.py (ResearchRuntimeError and ResearchConfigurationError messages)
    "Install requirements/research.txt to enable Codex research",
    "Set QUANT_INTERNAL_TOKEN before enabling research",
    "Codex is not signed in: sign in using the selected QUANT_CODEX_HOME, then retry",
    "Codex research did not complete successfully",
    "Codex returned an invalid research object",
    "Codex research exceeded its per-role time budget",
    "Codex research failed; check local authentication, MCP availability and model access",
    "Codex runtime cleanup failed; restart the research worker before retrying",
    "QUANT_INTERNAL_MCP_URL must be an HTTP(S) URL without credentials, query or fragment",
    "Remote internal MCP connections require HTTPS",
    "QUANT_CODEX_ROLE_TIMEOUT must be a number between 1 and 600 seconds",
})


def _safe_job_error(error) -> str:
    """Return the job's error only when it is an allowlisted message; otherwise an empty string."""
    if isinstance(error, str) and error in _SAFE_JOB_ERRORS:
        return "".join(ch for ch in error if ch.isprintable())[:160]
    return ""


# ---- default probes (real I/O; only ever called from run_diagnostics) ----

def _default_authentication():
    from quant_brain.core.http_security import load_api_keys
    keys = load_api_keys()  # ValueError here means the digest configuration is invalid
    return {"api_keys_configured": bool(keys),
            "internal_token_present": bool(os.environ.get("QUANT_INTERNAL_TOKEN"))}


_MAX_REPLY_BYTES = 65536


def _mcp_reply_is_valid(content_type: str, body: bytes) -> bool:
    """True only for a JSON-RPC 2.0 initialize result (plain JSON or one SSE event)."""
    content_type = content_type.lower()
    if "application/json" in content_type:
        candidates = [body.decode("utf-8", "strict")]
    elif "text/event-stream" in content_type:
        text = body.decode("utf-8", "strict")
        candidates = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
    else:
        return False
    for candidate in candidates:
        try:
            message = json.loads(candidate)
        except ValueError:
            continue
        result = message.get("result") if isinstance(message, dict) else None
        if (isinstance(message, dict) and message.get("jsonrpc") == "2.0" and message.get("id") == 1
                and isinstance(result, dict) and isinstance(result.get("protocolVersion"), str)):
            return True
    return False


def _default_inner_mcp():
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None  # surfaces the 3xx as HTTPError instead of following it

    url = os.environ.get("QUANT_INTERNAL_MCP_URL", "http://127.0.0.1:8001/mcp")
    try:
        parts = urlsplit(url)
        parts.port  # raises ValueError for a malformed port
        valid = (parts.scheme in {"http", "https"} and parts.hostname and not parts.username
                 and not parts.password and not parts.query and not parts.fragment)
    except ValueError:
        valid = False
    if not valid or (parts.scheme == "http" and parts.hostname not in _LOOPBACK_HOSTS):
        raise ProbeFailed("inner_mcp_misconfigured")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                  "clientInfo": {"name": "quant-diagnostics", "version": "0"}}}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    token = os.environ.get("QUANT_INTERNAL_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    # ProxyHandler({}) ignores proxy environment variables: this must reach the local MCP directly.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        with opener.open(request, timeout=5) as response:
            raw = response.read(_MAX_REPLY_BYTES + 1)
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            raise ProbeFailed("inner_mcp_rejected_token") from None
        if 300 <= exc.code < 400:
            raise ProbeFailed("inner_mcp_misconfigured") from None
        raise ProbeFailed("inner_mcp_unreachable") from None
    except Exception:
        raise ProbeFailed("inner_mcp_unreachable") from None
    try:
        valid_reply = len(raw) <= _MAX_REPLY_BYTES and _mcp_reply_is_valid(content_type, raw)
    except ValueError:  # includes UnicodeDecodeError
        valid_reply = False
    if not valid_reply:
        raise ProbeFailed("inner_mcp_misconfigured")


def _default_market_data():
    from quant_brain.core.instrument_resolver import YahooNseResolver
    return YahooNseResolver().check("TCS.NS").status


def _default_research_request():
    from quant_brain.core.research_service import ResearchService
    service = ResearchService()
    try:
        job = service.start("diagnostics", _REQUEST_PROMPT, ["TCS.NS"], depth="quick")
        job_id = job.get("id") if isinstance(job, dict) else None
        if not job_id:
            return {"status": "failed", "error": "Diagnostic job was not created"}
        deadline = time.monotonic() + DEFAULT_REQUEST_TIMEOUT
        while True:
            state = service.status("diagnostics", job_id)
            if state.get("status") in _TERMINAL:
                return {"status": state["status"], "error": state.get("error")}
            if time.monotonic() >= deadline:
                service.cancel("diagnostics", job_id)
                return {"status": "failed", "error": "Diagnostic job did not finish within the time limit"}
            time.sleep(2)
    finally:
        service.close()


def default_probes() -> dict:
    """Real probes, keyed by check. Building this dict performs no I/O."""
    return {
        "authentication": _default_authentication,
        "inner_mcp": _default_inner_mcp,
        "market_data": _default_market_data,
        "research_request": _default_research_request,
    }


# ---- checks ----

_AUTH_MISSING = (("api_keys_configured", "MCP_API_KEYS"), ("internal_token_present", "QUANT_INTERNAL_TOKEN"))


def _check_authentication(probe):
    name = "authentication"
    try:
        result = probe()
    except ProbeFailed as exc:
        return _check(name, FAILED, exc.code, "Authentication configuration is invalid")
    except Exception:
        return _check(name, FAILED, "auth_config_invalid", "Authentication configuration is invalid")
    if not isinstance(result, dict):
        return _check(name, FAILED, "auth_config_invalid", "Authentication probe returned an invalid result")
    missing = [variable for key, variable in _AUTH_MISSING if not result.get(key)]
    if missing:
        return _check(name, FAILED, "auth_not_configured", "Not configured: " + ", ".join(missing))
    return _check(name, OK, OK, "Bearer token digests and internal token are configured")


def _check_inner_mcp(probe):
    name = "inner_mcp"
    try:
        probe()
    except ProbeFailed as exc:
        details = {
            "inner_mcp_misconfigured": "QUANT_INTERNAL_MCP_URL is not a valid local or HTTPS URL",
            "inner_mcp_rejected_token": "Inner MCP rejected the internal token",
            "inner_mcp_unreachable": "Inner MCP did not respond at the configured URL",
        }
        return _check(name, FAILED, exc.code, details.get(exc.code, "Inner MCP check failed"))
    except Exception:
        return _check(name, FAILED, "inner_mcp_unreachable", "Inner MCP did not respond at the configured URL")
    return _check(name, OK, OK, "Inner MCP answered the initialize request")


_MARKET_CODES = {
    "valid": (OK, OK, "TCS.NS verified as an NSE listing"),
    "unknown": (FAILED, "market_data_symbol_unknown", "Provider reported TCS.NS as not an NSE listing"),
    "unavailable": (FAILED, "market_data_unavailable", "Market-data provider could not be reached or answered"),
}


def _check_market_data(probe):
    name = "market_data"
    try:
        status = probe()
    except Exception:
        status = None
    status = getattr(status, "status", status)  # accept an InstrumentCheck as well as a string
    if not isinstance(status, str):
        status = "unavailable"  # unhashable, None or malformed replies are not evidence
    outcome, code, detail = _MARKET_CODES.get(status, _MARKET_CODES["unavailable"])
    return _check(name, outcome, code, detail)


def _check_research_request(include_request, probe, prerequisites_ok):
    name = "research_request"
    if not include_request:
        return _check(name, SKIPPED, "not_requested", "not requested")
    if not prerequisites_ok:
        return _check(name, SKIPPED, "prerequisite_failed",
                      "skipped: authentication or inner MCP check failed")
    try:
        result = probe()
    except Exception:
        return _check(name, FAILED, "request_not_completed", "Diagnostic research job could not run")
    if not isinstance(result, dict):
        return _check(name, FAILED, "request_not_completed", "Diagnostic research probe returned an invalid result")
    status = result.get("status")
    if not isinstance(status, str):
        status = "failed"
    if status == "completed":
        return _check(name, OK, OK, "Quick research job completed")
    status = status if status == "cancelled" else "failed"
    text = _safe_job_error(result.get("error")) if status == "failed" else ""
    detail = f"Quick research job {status}" + (f": {text}" if text else "")
    return _check(name, FAILED, "request_not_completed", detail)


def run_diagnostics(probes=None, *, include_request=False) -> dict:
    """Run every check and return {"checks", "ok", "summary"}. ``ok`` ignores skipped checks."""
    defaults = default_probes()
    active = {**defaults, **(probes or {})}
    auth = _check_authentication(active["authentication"])
    inner = _check_inner_mcp(active["inner_mcp"])
    market = _check_market_data(active["market_data"])
    prerequisites_ok = auth["status"] == OK and inner["status"] == OK
    request = _check_research_request(include_request, active["research_request"], prerequisites_ok)
    checks = [auth, inner, market, request]
    failed = [c["code"] for c in checks if c["status"] == FAILED]
    skipped = sum(1 for c in checks if c["status"] == SKIPPED)
    ok = not failed
    if ok:
        summary = f"All {len(checks) - skipped} requested checks passed" + (f"; {skipped} skipped" if skipped else "")
    else:
        summary = f"{len(failed)} failed: " + ", ".join(failed) + (f"; {skipped} skipped" if skipped else "")
    return {"checks": checks, "ok": ok, "summary": summary}
