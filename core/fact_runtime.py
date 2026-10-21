"""Process-wide FactService for the MCP fact tools (gated like the research service)."""
from __future__ import annotations

import os
import threading

from core.fact_service import FactService

_service: FactService | None = None
_service_guard = threading.Lock()


def get_fact_service() -> FactService:
    """Return the shared FactService on the default research database.

    Shares the QUANT_RESEARCH_ENABLED gate with the research tools. No provider is
    configured, so these tools only read, record and calculate over stored facts.
    Nothing touches the filesystem until the first call that needs the database.
    """
    global _service
    if os.getenv("QUANT_RESEARCH_ENABLED", "").lower() not in {"1", "true"}:
        raise ValueError("Fact tools are disabled. Set QUANT_RESEARCH_ENABLED=1 to enable them.")
    with _service_guard:
        if _service is None:
            _service = FactService()
    return _service
