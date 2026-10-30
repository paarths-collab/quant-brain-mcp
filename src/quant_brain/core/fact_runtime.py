"""Process-wide FactService for the MCP fact tools (gated like the research service)."""
from __future__ import annotations

import os
import threading

from quant_brain.core.fact_service import FactService

_service: FactService | None = None
_service_guard = threading.Lock()


def get_fact_service() -> FactService:
    """Return the shared FactService on the default research database.

    Enabled by QUANT_RESEARCH_ENABLED or QUANT_THESIS_ENABLED. The latter enables
    deterministic facts/filings without enabling research agents. No provider is
    configured, so these tools only read, record and calculate over stored facts.
    Nothing touches the filesystem until the first call that needs the database.
    """
    global _service
    if not any(os.getenv(flag, "").lower() in {"1", "true"}
               for flag in ("QUANT_RESEARCH_ENABLED", "QUANT_THESIS_ENABLED")):
        raise ValueError("Fact tools are disabled. Set QUANT_THESIS_ENABLED=1 for deterministic facts/filings, "
                         "or QUANT_RESEARCH_ENABLED=1 for the research setup.")
    with _service_guard:
        if _service is None:
            _service = FactService()
    return _service
