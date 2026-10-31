"""Retired runtime boundaries and safe historical trace interpretation."""
from types import SimpleNamespace

import pytest

from quant_brain.core.research_runtime import CodexResearchRuntime, ResearchRetiredError


@pytest.mark.parametrize('kwargs', [{}, {'sdk_factory': lambda: pytest.fail('SDK invoked')}, {'timeout_seconds': 1}])
def test_runtime_is_retired_before_configuration_or_execution(kwargs, monkeypatch, tmp_path):
    profile = tmp_path / 'profile'
    monkeypatch.setenv('QUANT_CODEX_HOME', str(profile))
    monkeypatch.setenv('QUANT_INTERNAL_MCP_URL', 'invalid-secret-configuration')
    with pytest.raises(ResearchRetiredError, match='retired') as captured:
        CodexResearchRuntime(**kwargs)
    assert captured.value.code == 'legacy_runtime_retired'
    assert 'invalid-secret-configuration' not in str(captured.value)
    assert not profile.exists()


def test_execution_events_only_capture_safe_observed_metadata():
    from quant_brain.core.research_runtime import _execution_events
    observed = SimpleNamespace(items=[
        SimpleNamespace(root=SimpleNamespace(type="mcpToolCall", server="quant_internal", tool="get_quote", status="failed", error="private error", arguments="private args", result="private result")),
        SimpleNamespace(root=SimpleNamespace(type="webSearch", query="private query", results=["private data"])),
        SimpleNamespace(root=SimpleNamespace(type="mcpToolCall", server="unrelated", tool="private tool", status="completed")),
        SimpleNamespace(root=SimpleNamespace(type="agentMessage", text="private reasoning")),
    ])
    assert _execution_events(observed) == [
        {"type": "mcpToolCall", "server": "quant_internal", "tool": "get_quote", "status": "failed", "has_error": True},
        {"type": "webSearch"},
    ]


def test_completed_transport_with_nested_tool_error_is_not_all_pass():
    from quant_brain.core.research_runtime import _execution_events
    item = SimpleNamespace(type="mcpToolCall", server="quant_internal", tool="analyze_trend",
                           status="completed", error=None,
                           result=SimpleNamespace(structured_content={"indicators": {
                               "zigzag": {"error": "private provider detail"}}}, content=[]))
    events = _execution_events(SimpleNamespace(items=[item]))
    assert events[0]["has_error"] is True
    assert "private" not in str(events)


def test_completed_transport_json_text_error_is_detected():
    from quant_brain.core.research_runtime import _execution_events
    item = SimpleNamespace(type="mcpToolCall", server="quant_internal", tool="get_quote",
                           status="completed", error=None,
                           result=SimpleNamespace(structured_content=None,
                               content=[{"type": "text", "text": '{"quotes":{"X":{"error":"missing"}}}'}]))
    assert _execution_events(SimpleNamespace(items=[item]))[0]["has_error"] is True
