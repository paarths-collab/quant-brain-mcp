"""No graph entry point can schedule embedded model execution."""
import asyncio
import pytest
from quant_brain.core.research_graph import build_research_graph, run_role_graph
from quant_brain.core.research_runtime import ResearchRetiredError


def test_sync_graph_retired_without_invoking_roles():
    with pytest.raises(ResearchRetiredError):
        build_research_graph(lambda *args: pytest.fail('role invoked'), 'quick')


def test_async_graph_retired_without_invoking_roles():
    with pytest.raises(ResearchRetiredError):
        asyncio.run(run_role_graph(lambda *args: pytest.fail('role invoked'), 'deep'))
