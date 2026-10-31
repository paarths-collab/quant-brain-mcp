"""Fail-closed compatibility for retired embedded agent scheduling."""
from quant_brain.core.research_runtime import ResearchRetiredError


def build_research_graph(*args, **kwargs):
    raise ResearchRetiredError()


async def run_role_graph(*args, **kwargs):
    raise ResearchRetiredError()
