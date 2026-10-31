"""Process-wide FactService for the MCP fact tools (gated like the research service)."""
from __future__ import annotations

import os
import threading

from quant_brain.core.fact_service import FactService

_service: FactService | None = None
_service_guard = threading.Lock()


def get_fact_service() -> FactService:
    """Return the shared FactService on the default research database.

    Enabled by default; QUANT_THESIS_ENABLED=0 explicitly disables persisted facts.
    Legacy research flags never activate model execution. No provider is
    configured, so these tools only read, record and calculate over stored facts.
    Nothing touches the filesystem until the first call that needs the database.
    """
    global _service
    # Legacy flags never enable model execution. An explicit thesis=false still
    # disables persisted financial operations; an unset flag defaults to enabled.
    if os.getenv("QUANT_THESIS_ENABLED", "1").lower() not in {"1", "true", "yes"}:
        raise ValueError("Fact tools are disabled. Set QUANT_THESIS_ENABLED=1 for deterministic facts/filings.")
    with _service_guard:
        if _service is None:
            _service = FactService()
    return _service
