"""Lazy runtime for deterministic thesis monitoring; no research agent is started."""
from __future__ import annotations

import os
import threading

from quant_brain.core.thesis_service import ThesisService

_service: ThesisService | None = None
_guard = threading.Lock()


def get_thesis_service() -> ThesisService:
    global _service
    if os.getenv("QUANT_THESIS_ENABLED", "1").lower() not in {"1", "true"}:
        raise ValueError("Thesis Watch is disabled. Set QUANT_THESIS_ENABLED=1 to enable it.")
    with _guard:
        if _service is None:
            _service = ThesisService()
    return _service
