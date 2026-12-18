"""One-command, local-only research demo and stdio MCP entry point."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import uvicorn

from core.focused_research import FocusedRuntime, FocusedService, ResearchData, render_report
from core.http_security import SecureMCPMiddleware
from core.research_store import ResearchStore
from core.research_tools import FOCUSED_TOOLS


@contextmanager
def internal_server(data):
    """One private tool server, ephemeral port/token, lifetime owned by the launcher."""
    mcp = FastMCP("quant_internal", stateless_http=True, log_level="WARNING",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*"], allowed_origins=[]))
    def threaded_tool(name):
        async def call(ticker: str) -> dict:
            return await asyncio.to_thread(getattr(data, name), ticker)
        call.__doc__ = getattr(data, name).__doc__
        return call
    for name in FOCUSED_TOOLS:
        mcp.add_tool(threaded_tool(name), name=name,
                     annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
    token = secrets.token_urlsafe(32)
    app = SecureMCPMiddleware(mcp.streamable_http_app(),
        keys={"demo-worker": hashlib.sha256(token.encode()).hexdigest()},
        requests_per_minute=120, max_inflight=4, max_streams=4, max_waiting=8, wait_seconds=10)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    previous = {name: os.environ.get(name) for name in ("QUANT_INTERNAL_TOKEN", "QUANT_INTERNAL_MCP_URL")}
    os.environ["QUANT_INTERNAL_TOKEN"] = token
    os.environ["QUANT_INTERNAL_MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
    try:
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started:
            if not thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Private research tools could not start")
            time.sleep(0.02)
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def create_public_server(service, *, offline=False):
    """Local stdio only: the host process is the owner; no public HTTP interface."""
    mode = "offline_scripted" if offline else "live"
    mcp = FastMCP("quant-brain", log_level="WARNING", instructions=(
        "Research one NSE stock using four roles. Start a job, poll at five-second intervals, "
        "and retrieve its report. Show data gaps and source references. No trading advice. "
        + ("OFFLINE DEMO: synthetic data and scripted roles only." if offline else "")))

    @mcp.tool()
    def start_research(ticker: str, question: str = "Explain the business, recent developments, historical performance and main risks.") -> dict:
        """Start the four-role workflow for one NSE symbol; returns a job ID immediately."""
        if offline and ticker.strip().upper() != "DEMO.NS":
            return {"error": "Offline mode uses the fictional DEMO.NS symbol only", "mode": mode}
        try:
            return {**service.start("local-stdio", question, [ticker]), "mode": mode}
        except ValueError as exc:
            return {"error": str(exc), "mode": mode}

    @mcp.tool()
    def get_research_status(job_id: str) -> dict:
        """Poll progress: company and quant, then auditor, then synthesizer. Wait five seconds between polls."""
        return {**service.status("local-stdio", job_id), "mode": mode}

    @mcp.tool()
    def get_research_report(job_id: str) -> dict:
        """Return reviewed claims, sources, actual tool outputs, stage history and readable report."""
        result = {**service.report("local-stdio", job_id), "mode": mode}
        if result.get("report"):
            result["markdown"] = render_report(result["report"], offline=offline)
        return result

    @mcp.tool()
    def cancel_research(job_id: str) -> dict:
        """Cancel a queued or running local research job."""
        return {**service.cancel("local-stdio", job_id), "mode": mode}

    return mcp


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Synthetic data and scripted roles; no model account required")
    parser.add_argument("--missing-data", action="store_true", help="Demonstrate missing prices in offline mode")
    parser.add_argument("--mcp", action="store_true", help="Expose four job tools over local stdio")
    parser.add_argument("--ticker", default=None)
    parser.add_argument("--question", default="Explain the business, recent developments, historical performance and main risks.")
    parser.add_argument("--output", type=Path, default=Path(".quant-brain/demo"))
    args = parser.parse_args(argv)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("mcp").setLevel(logging.WARNING)
    if args.missing_data and not args.offline:
        parser.error("--missing-data requires --offline")
    if args.offline and args.ticker and args.ticker.upper() != "DEMO.NS":
        parser.error("Offline mode uses fictional DEMO.NS, not a real stock")
    from core.demo_runtime import DemoRuntime
    factory = DemoRuntime if args.offline else FocusedRuntime
    args.output.mkdir(parents=True, exist_ok=True)
    service = FocusedService(ResearchStore(args.output / "jobs.sqlite3"), factory)
    data = ResearchData(offline=args.offline, missing_data=args.missing_data)
    try:
        with internal_server(data):
            public = create_public_server(service, offline=args.offline)
            try:
                if args.mcp:
                    public.run(transport="stdio")
                    return 0
                ticker = args.ticker or ("DEMO.NS" if args.offline else "TCS.NS")
                job = service.start("local-stdio", args.question, [ticker])
                previous_events = 0
                while True:
                    stored = service.store.get("local-stdio", job["id"])
                    for event in stored["events"][previous_events:]:
                        print(f"{event['role']}: {event['payload']['status']}", file=sys.stderr, flush=True)
                    previous_events = len(stored["events"])
                    if stored["status"] in {"completed", "failed", "cancelled"}:
                        break
                    time.sleep(0.25)
                if stored["status"] != "completed":
                    print(stored["error"] or stored["status"], file=sys.stderr)
                    return 1
                result = service.report("local-stdio", job["id"])
                result["mode"] = "offline_scripted" if args.offline else "live"
                markdown = render_report(result["report"], offline=args.offline)
                # Unique names preserve past successful and failure-case demonstrations.
                destination = args.output / job["id"]
                destination.with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n")
                destination.with_suffix(".md").write_text(markdown)
                print(markdown)
                print(f"Saved report: {destination.with_suffix('.md').resolve()}")
                return 0
            finally:
                service.close()
    except (RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
