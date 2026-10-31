"""Fail-closed compatibility for the retired embedded research runtime.

No model SDK, login, subprocess or model configuration is loaded here. Trace
classification remains available for interpreting historical execution records.
"""
import json

RETIRED_CODE = "legacy_runtime_retired"
RETIRED_MESSAGE = "Embedded model research is retired. Historical reports remain available; use deterministic filing and fact tools for new research."


class ResearchRuntimeError(RuntimeError):
    """A safe-to-display research failure."""


class ResearchConfigurationError(ResearchRuntimeError, ValueError):
    """Historical exception compatibility."""


class ResearchRetiredError(ResearchRuntimeError):
    code = RETIRED_CODE

    def __init__(self):
        super().__init__(RETIRED_MESSAGE)


def _execution_events(result) -> list[dict]:
    """Record SDK-observed tool use without prompts, arguments, results or URLs."""
    from quant_brain.core.report_models import HISTORICAL_TOOL_NAMES as ALLOWED_TOOLS

    events = []
    for wrapped in getattr(result, "items", ()):
        item = getattr(wrapped, "root", wrapped)
        kind = getattr(item, "type", None)
        if kind == "mcpToolCall":
            if getattr(item, "server", None) != "quant_internal" or getattr(item, "tool", None) not in ALLOWED_TOOLS:
                continue
            status = getattr(item, "status", None)
            status = getattr(status, "value", status)
            tool_result = getattr(item, "result", None)
            payload = getattr(tool_result, "structured_content", None)
            error_types = _payload_error_types(payload)
            for block in getattr(tool_result, "content", ()):
                text = block.get("text") if isinstance(block, dict) else getattr(block, "text", None)
                if isinstance(text, str):
                    try:
                        error_types += _payload_error_types(json.loads(text))
                    except (ValueError, TypeError):
                        pass
            has_error = getattr(item, "error", None) is not None or bool(error_types)
            event = {"type": "mcpToolCall", "server": "quant_internal", "tool": item.tool,
                     "status": status if status in {"completed", "failed", "inProgress"} else "unknown",
                     "has_error": has_error}
            classified = _classified_error_type(error_types)
            if classified is not None:
                event["error_type"] = classified
            events.append(event)
        elif kind == "webSearch":
            events.append({"type": "webSearch"})
    return events


def _payload_has_error(payload) -> bool:
    """Detect tool-level failures even when the HTTP/SDK call completed.

    Store only a boolean; provider messages and private tool values stay out of
    the execution trace. Partial grouped-indicator failures count as partial work.
    """
    if isinstance(payload, dict):
        if payload.get("error") or payload.get("isError") is True:
            return True
        return any(_payload_has_error(value) for value in payload.values())
    if isinstance(payload, list):
        return any(_payload_has_error(value) for value in payload)
    return False


def _payload_error_types(payload) -> list:
    """One entry per error object in a tool payload (same test as _payload_has_error).

    Each entry is that object's string error_type, or None when it carries none.
    """
    found: list = []
    if isinstance(payload, dict):
        if payload.get("error") or payload.get("isError") is True:
            error_type = payload.get("error_type")
            found.append(error_type if isinstance(error_type, str) else None)
        for value in payload.values():
            found += _payload_error_types(value)
    elif isinstance(payload, list):
        for value in payload:
            found += _payload_error_types(value)
    return found


_CLASSIFIED_ERROR_TYPES = frozenset({"no_data", "provider_error", "invalid_input"})


def _classified_error_type(found: list):
    """The event's error_type: only when every error object carries one whitelisted label and they all agree.

    Unknown strings, unclassified errors and mixed sets return None, so the caller omits the key.
    """
    if found and all(item in _CLASSIFIED_ERROR_TYPES for item in found) and len(set(found)) == 1:
        return found[0]
    return None


class CodexResearchRuntime:
    """Historical import compatibility; construction cannot start execution."""

    def __init__(self, *args, **kwargs):
        raise ResearchRetiredError()
