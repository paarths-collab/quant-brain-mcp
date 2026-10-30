"""Setup diagnostics tests: fake probes only, no network, no real credentials."""
import importlib
import json
import socket
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import quant_brain.cli.research as research_cli
from quant_brain.core import diagnostics
from quant_brain.core.diagnostics import ProbeFailed, run_diagnostics

FAKE_SECRET = "fake-internal-token-SECRET-4242"


def ok_probes(**overrides):
    probes = {
        "authentication": lambda: {"api_keys_configured": True, "internal_token_present": True},
        "inner_mcp": lambda: None,
        "market_data": lambda: "valid",
        "research_request": lambda: {"status": "completed", "error": None},
    }
    probes.update(overrides)
    return probes


def by_name(result):
    return {check["name"]: check for check in result["checks"]}


def test_all_ok_without_request():
    result = run_diagnostics(ok_probes(), include_request=False)
    checks = by_name(result)
    assert result["ok"] is True
    assert [c["name"] for c in result["checks"]] == ["authentication", "inner_mcp", "market_data", "research_request"]
    assert checks["authentication"]["status"] == "ok"
    assert checks["inner_mcp"]["status"] == "ok"
    assert checks["market_data"]["status"] == "ok"
    assert checks["research_request"] == {"name": "research_request", "status": "skipped",
                                          "code": "not_requested", "detail": "not requested"}


def test_all_ok_with_request():
    result = run_diagnostics(ok_probes(), include_request=True)
    assert result["ok"] is True
    assert by_name(result)["research_request"]["status"] == "ok"


def test_authentication_missing_digests_has_own_code():
    probes = ok_probes(authentication=lambda: {"api_keys_configured": False, "internal_token_present": True})
    result = run_diagnostics(probes, include_request=True)
    checks = by_name(result)
    assert result["ok"] is False
    assert checks["authentication"]["code"] == "auth_not_configured"
    assert "MCP_API_KEYS" in checks["authentication"]["detail"]
    assert checks["inner_mcp"]["status"] == "ok"
    assert checks["market_data"]["status"] == "ok"
    assert checks["research_request"]["code"] == "prerequisite_failed"


def test_missing_internal_token_is_auth_not_configured():
    probes = ok_probes(authentication=lambda: {"api_keys_configured": True, "internal_token_present": False})
    checks = by_name(run_diagnostics(probes))
    assert checks["authentication"]["code"] == "auth_not_configured"
    assert "QUANT_INTERNAL_TOKEN" in checks["authentication"]["detail"]


def test_invalid_auth_configuration_is_auth_config_invalid():
    def broken():
        raise ValueError("MCP_API_KEYS must map unique owner IDs")
    checks = by_name(run_diagnostics(ok_probes(authentication=broken), include_request=True))
    assert checks["authentication"]["code"] == "auth_config_invalid"
    assert checks["research_request"]["code"] == "prerequisite_failed"


def test_inner_mcp_unreachable_does_not_mask_market_data():
    def down():
        raise ProbeFailed("inner_mcp_unreachable")
    result = run_diagnostics(ok_probes(inner_mcp=down), include_request=True)
    checks = by_name(result)
    assert result["ok"] is False
    assert checks["inner_mcp"]["code"] == "inner_mcp_unreachable"
    assert checks["authentication"]["status"] == "ok"
    assert checks["market_data"]["status"] == "ok"
    assert checks["research_request"]["code"] == "prerequisite_failed"


def test_inner_mcp_rejected_token_code():
    def rejected():
        raise ProbeFailed("inner_mcp_rejected_token")
    checks = by_name(run_diagnostics(ok_probes(inner_mcp=rejected)))
    assert checks["inner_mcp"]["code"] == "inner_mcp_rejected_token"


def test_market_data_unavailable_is_distinct_from_unknown():
    unavailable = by_name(run_diagnostics(ok_probes(market_data=lambda: "unavailable")))
    unknown = by_name(run_diagnostics(ok_probes(market_data=lambda: "unknown")))
    assert unavailable["market_data"]["code"] == "market_data_unavailable"
    assert unknown["market_data"]["code"] == "market_data_symbol_unknown"
    assert unavailable["market_data"]["status"] == unknown["market_data"]["status"] == "failed"


def test_market_data_exception_maps_to_unavailable_and_request_still_runs():
    def boom():
        raise OSError("network down")
    result = run_diagnostics(ok_probes(market_data=boom), include_request=True)
    checks = by_name(result)
    assert checks["market_data"]["code"] == "market_data_unavailable"
    assert checks["research_request"]["status"] == "ok"
    assert result["ok"] is False


def test_request_failed_and_cancelled_report_safe_status_text():
    failed = by_name(run_diagnostics(ok_probes(research_request=lambda: {"status": "failed", "error": "Codex is not signed in: sign in using the selected QUANT_CODEX_HOME, then retry"}),
                                     include_request=True))
    cancelled = by_name(run_diagnostics(ok_probes(research_request=lambda: {"status": "cancelled", "error": None}),
                                        include_request=True))
    assert failed["research_request"]["code"] == "request_not_completed"
    assert "Codex is not signed in" in failed["research_request"]["detail"]
    assert cancelled["research_request"]["code"] == "request_not_completed"
    assert "cancelled" in cancelled["research_request"]["detail"]


def test_request_probe_exception_does_not_expose_message():
    def boom():
        raise RuntimeError(f"upstream echoed {FAKE_SECRET}")
    checks = by_name(run_diagnostics(ok_probes(research_request=boom), include_request=True))
    assert checks["research_request"]["code"] == "request_not_completed"
    assert FAKE_SECRET not in json.dumps(checks)


def test_secrets_in_probe_exceptions_never_appear_in_output(monkeypatch, capsys):
    monkeypatch.setenv("QUANT_INTERNAL_TOKEN", FAKE_SECRET)

    def leak_auth():
        raise RuntimeError(f"bad digest {FAKE_SECRET}")

    def leak_inner():
        raise OSError(f"connect failed for http://user:{FAKE_SECRET}@127.0.0.1:8001/mcp")

    def leak_market():
        raise ValueError(FAKE_SECRET)

    probes = ok_probes(authentication=leak_auth, inner_mcp=leak_inner, market_data=leak_market,
                       research_request=lambda: {"status": "failed", "error": f"echo {FAKE_SECRET}"})
    result = run_diagnostics(probes, include_request=True)
    rendered = json.dumps(result) + str(result) + research_cli._format_diagnostics(result)
    assert FAKE_SECRET not in rendered
    assert result["ok"] is False


def test_request_status_text_scrubs_configured_token(monkeypatch):
    monkeypatch.setenv("QUANT_INTERNAL_TOKEN", FAKE_SECRET)
    result = run_diagnostics(ok_probes(research_request=lambda: {"status": "failed", "error": f"x {FAKE_SECRET} y"}),
                             include_request=True)
    assert FAKE_SECRET not in json.dumps(result)


def test_request_skipped_without_calling_probe_when_prerequisites_fail():
    calls = []

    def request():
        calls.append(1)
        return {"status": "completed"}

    probes = ok_probes(authentication=lambda: {"api_keys_configured": False, "internal_token_present": False},
                       research_request=request)
    checks = by_name(run_diagnostics(probes, include_request=True))
    assert calls == []
    assert checks["research_request"]["status"] == "skipped"
    assert "authentication" in checks["research_request"]["detail"]


def test_importing_module_performs_no_io(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("I/O during import")

    monkeypatch.delitem(sys.modules, "quant_brain.core.diagnostics", raising=False)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr("builtins.open", forbidden)
    module = importlib.import_module("quant_brain.core.diagnostics")
    assert callable(module.run_diagnostics)


def _set_fake(monkeypatch, **overrides):
    monkeypatch.setattr(diagnostics, "default_probes", lambda: ok_probes(**overrides))


def test_cli_diagnose_exit_zero_when_all_ok(monkeypatch, capsys):
    _set_fake(monkeypatch)
    assert research_cli.main(["diagnose"]) == 0
    out = capsys.readouterr().out
    assert "authentication" in out and "market_data" in out and "research_request" in out
    assert "OK:" in out


def test_cli_diagnose_exit_one_on_failure(monkeypatch, capsys):
    _set_fake(monkeypatch, market_data=lambda: "unknown")
    assert research_cli.main(["diagnose"]) == 1
    assert "market_data_symbol_unknown" in capsys.readouterr().out


def test_cli_diagnose_skipped_request_does_not_fail(monkeypatch):
    _set_fake(monkeypatch)
    assert research_cli.main(["diagnose"]) == 0


def test_cli_include_request_runs_request_probe(monkeypatch, capsys):
    calls = []
    _set_fake(monkeypatch, research_request=lambda: calls.append(1) or {"status": "failed", "error": "nope"})
    assert research_cli.main(["diagnose", "--include-request", "--json"]) == 1
    assert calls == [1]


def test_cli_json_output_parses(monkeypatch, capsys):
    _set_fake(monkeypatch)
    assert research_cli.main(["diagnose", "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["ok"] is True
    assert [c["name"] for c in parsed["checks"]] == ["authentication", "inner_mcp", "market_data", "research_request"]
    assert all({"name", "status", "detail", "code"} <= set(c) for c in parsed["checks"])


def test_cli_json_exit_code_for_failure(monkeypatch, capsys):
    def down():
        raise ProbeFailed("inner_mcp_unreachable")

    _set_fake(monkeypatch, inner_mcp=down)
    assert research_cli.main(["diagnose", "--json", "--include-request"]) == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["ok"] is False
    assert {c["code"] for c in parsed["checks"]} >= {"inner_mcp_unreachable", "prerequisite_failed"}


def test_cli_diagnose_only_flags_rejected_for_other_commands():
    with pytest.raises(SystemExit) as error:
        research_cli.main(["check", "--json"])
    assert error.value.code == 2
    with pytest.raises(SystemExit) as error:
        research_cli.main(["login", "--include-request"])
    assert error.value.code == 2


def test_unhashable_or_malformed_probe_returns_are_failed_not_type_errors():
    checks = by_name(run_diagnostics(ok_probes(
        authentication=lambda: ["not", "a", "dict"],
        market_data=lambda: ["unhashable"],
    ), include_request=True))
    assert checks["authentication"]["code"] == "auth_config_invalid"
    assert checks["market_data"]["code"] == "market_data_unavailable"
    assert checks["research_request"]["code"] == "prerequisite_failed"
    for probe in (lambda: {"status": ["unhashable"], "error": {"x": 1}}, lambda: "text"):
        result = run_diagnostics(ok_probes(research_request=probe), include_request=True)
        assert by_name(result)["research_request"]["code"] == "request_not_completed"
    assert by_name(run_diagnostics(ok_probes(research_request=lambda: {"status": ["x"], "error": {"x": 1}}),
                                   include_request=True))["research_request"]["detail"] == "Quick research job failed"


def test_job_error_text_is_shown_only_when_allowlisted():
    unsafe = "upstream said http://user:pw@example.com token=abc"
    checks = by_name(run_diagnostics(ok_probes(
        research_request=lambda: {"status": "failed", "error": unsafe}), include_request=True))
    assert checks["research_request"]["detail"] == "Quick research job failed"
    assert "pw" not in json.dumps(checks)
    allowed = "Codex is not signed in: sign in using the selected QUANT_CODEX_HOME, then retry"
    checks = by_name(run_diagnostics(ok_probes(
        research_request=lambda: {"status": "failed", "error": allowed}), include_request=True))
    assert allowed in checks["research_request"]["detail"]


# ---- default inner_mcp probe against a loopback-only fake server ----

class _FakeMCPHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        good = {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26", "capabilities": {},
                                                       "serverInfo": {"name": "fake", "version": "1"}}}
        if self.path == "/ok":
            self._send(200, "application/json", json.dumps(good).encode())
        elif self.path == "/sse":
            self._send(200, "text/event-stream", b"event: message\ndata: " + json.dumps(good).encode() + b"\n\n")
        elif self.path == "/redirect":
            self.send_response(307)
            self.send_header("Location", "/ok")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path == "/nonjson":
            self._send(200, "text/html", b"<html>not mcp</html>")
        elif self.path == "/wrong-id":
            self._send(200, "application/json", json.dumps(dict(good, id=2)).encode())
        elif self.path == "/401":
            self._send(401, "application/json", b"{}")
        else:
            self._send(500, "text/plain", b"boom")

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def fake_mcp(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeMCPHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.delenv("QUANT_INTERNAL_TOKEN", raising=False)
    try:
        yield lambda path: (monkeypatch.setenv("QUANT_INTERNAL_MCP_URL",
                                               f"http://127.0.0.1:{server.server_address[1]}{path}"), None)[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("path", ["/ok", "/sse"])
def test_default_inner_mcp_accepts_valid_initialize_reply(fake_mcp, path):
    fake_mcp(path)
    assert diagnostics._default_inner_mcp() is None


@pytest.mark.parametrize("path, code", [
    ("/redirect", "inner_mcp_misconfigured"),
    ("/nonjson", "inner_mcp_misconfigured"),
    ("/wrong-id", "inner_mcp_misconfigured"),
    ("/401", "inner_mcp_rejected_token"),
    ("/500", "inner_mcp_unreachable"),
])
def test_default_inner_mcp_failure_codes(fake_mcp, path, code):
    fake_mcp(path)
    with pytest.raises(ProbeFailed) as error:
        diagnostics._default_inner_mcp()
    assert error.value.code == code
