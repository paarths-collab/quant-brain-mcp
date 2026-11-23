"""Synthetic catalog and real registered-wrapper enforcement checks (no providers)."""
import asyncio
import inspect
import json
from pathlib import Path

import pytest

from quant_brain.core.http_security import authenticated_owner
from quant_brain.core.tool_policy import (
    KNOWN_TOOLS, MARKET_WRITES, WRITE_TOOLS, annotations_for, require_policy,
)


CONTRACT = json.loads((Path(__file__).parents[1] / "docs/engineering/release-catalog.json").read_text())


def test_exact_registered_catalog_matches_frozen_101_name_contract():
    from quant_brain.mcp.server import mcp
    tools = asyncio.run(mcp.list_tools())
    actual = [tool.name for tool in tools]
    assert len(actual) == len(set(actual)) == 101
    assert set(actual) == set(CONTRACT["expected_catalog"])
    assert set(actual) <= KNOWN_TOOLS
    assert {item["name"] for item in CONTRACT["baseline"]} <= set(actual)


def test_unknown_names_cannot_register_or_receive_read_privilege():
    from quant_brain.mcp.server import tracked_tool
    def unclassified_synthetic_tool():
        pytest.fail("unclassified service was called")
    with pytest.raises(ValueError, match="Unclassified"):
        tracked_tool("synthetic")(unclassified_synthetic_tool)
    with pytest.raises(ValueError, match="Unclassified"):
        annotations_for("unclassified_synthetic_tool")
    with pytest.raises(ValueError, match="Unclassified"):
        require_policy("unclassified_synthetic_tool")


@pytest.mark.parametrize("name", sorted(MARKET_WRITES))
def test_each_new_mutating_registered_wrapper_refuses_before_service(name, tmp_path, monkeypatch):
    from quant_brain.mcp import market_tools, server
    from quant_brain.core import thesis_runtime
    monkeypatch.setenv("QUANT_READ_ONLY", "1")
    monkeypatch.setenv("QUANT_RESEARCH_DB", str(tmp_path / "must-not-exist.sqlite"))
    monkeypatch.setattr(market_tools, "_call", lambda *a, **k: pytest.fail("read-only reached service dispatch"))
    monkeypatch.setattr(thesis_runtime, "get_thesis_service", lambda: pytest.fail("read-only initialized service"))
    fn = getattr(server, name)
    arguments = {p.name: {"query": "SYNTH", "entity_id": "IN:SYNTH", "entity_ids": ["IN:SYNTH"],
                         "operation": "company_review", "metrics": ["revenue"],
                         "as_of": "2025-06-01T00:00:00Z"}[p.name]
                 for p in inspect.signature(fn).parameters.values() if p.default is inspect.Parameter.empty}
    owner = authenticated_owner.set("synthetic-owner")
    try:
        response = fn(**arguments)
        assert response["code"] == "read_only_mode"
        protocol = asyncio.run(server.mcp.call_tool(name, arguments))
        assert "read_only_mode" in str(protocol)
    finally:
        authenticated_owner.reset(owner)
    assert not list(tmp_path.iterdir())
    assert name in WRITE_TOOLS
    assert annotations_for(name).readOnlyHint is False


@pytest.mark.parametrize("prefix", ["nse", "us"])
@pytest.mark.parametrize("operation", ["get_quote", "get_history"])
def test_network_read_annotations_are_not_mutation_annotations(prefix, operation):
    annotation = annotations_for(f"{prefix}_{operation}")
    assert annotation.readOnlyHint is True
    assert annotation.openWorldHint is True


def test_chart_aliases_have_artifact_write_policy():
    for name in ("generate_chart_pack", "generate_charts", "plot_charts"):
        assert name in WRITE_TOOLS
        assert annotations_for(name).readOnlyHint is False
