"""Owner-scoped historical research reads with retired execution controls.

Constructing, reading or closing this service never starts a worker, performs
recovery, resolves symbols, or loads a model runtime. Unfinished jobs are changed
only by the explicit store migration.
"""
from __future__ import annotations

import asyncio
import threading

from quant_brain.core.instrument_resolver import (  # noqa: F401
    SymbolCheckUnavailableError, UnsupportedSymbolError,
)
from quant_brain.core.research_runtime import RETIRED_CODE, RETIRED_MESSAGE
from quant_brain.core.research_store import ResearchStore


def retired_result():
    return {"error": RETIRED_MESSAGE, "code": RETIRED_CODE, "status": "retired"}


class ResearchService:
    def __init__(self, store=None, runtime_factory=None, timeout=900, instrument_resolver=None):
        # Accept old constructor arguments so historical readers need no model
        # configuration. Runtime factories and resolvers are never invoked.
        self.store = store if store is not None else ResearchStore()

    @staticmethod
    def _require_owner(owner):
        if not owner:
            raise ValueError("Authentication required")

    def start(self, owner, question, tickers, depth="standard"):
        self._require_owner(owner)
        return retired_result()

    def status(self, owner, job_id):
        self._require_owner(owner)
        job = self.store.get(owner, job_id)
        if job is None:
            return {"error": "Research job not found"}
        result = {k: job[k] for k in ("id", "status", "stage", "created", "updated", "tickers", "depth", "error")}
        result["execution_active"] = False
        result["migration_required"] = job["status"] in {"queued", "running"}
        return result

    def report(self, owner, job_id):
        self._require_owner(owner)
        job = self.store.get(owner, job_id)
        if job is None:
            return {"error": "Research job not found"}
        if job["status"] != "completed":
            return {"status": job["status"], "stage": job["stage"], "error": job["error"], "report": None,
                    "execution_active": False, "migration_required": job["status"] in {"queued", "running"}}
        return {"id": job_id, "status": "completed", "report": job["report"], "events": job["events"]}

    def cancel(self, owner, job_id):
        self._require_owner(owner)
        job = self.store.get(owner, job_id)
        if job is None:
            return {"error": "Research job not found"}
        return {**retired_result(), "legacy_job_status": job["status"]}

    def close(self):
        """No execution resources exist to close or reconcile."""


_service = None
_service_guard = threading.Lock()


def get_research_service():
    """Historical access is independent of retired model enablement flags."""
    global _service
    with _service_guard:
        if _service is None:
            _service = ResearchService()
    return _service


class ResearchLifecycle:
    """Cleanup only at ASGI server shutdown, never FastMCP per-request lifespan."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global _service
        if scope["type"] != "lifespan":
            return await self.app(scope, receive, send)
        try:
            await self.app(scope, receive, send)
        finally:
            with _service_guard:
                service, _service = _service, None
            if service is not None:
                await asyncio.to_thread(service.close)
