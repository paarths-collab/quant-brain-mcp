"""Compatibility imports for reports from the retired embedded research workflow."""
from quant_brain.core.report_models import (  # noqa: F401
    MAX_INVOCATIONS, Claim, ClaimState, ClaimStateName, Evidence, Findings,
    ResearchReport, RetrievalState, StrictModel, ToolEvidenceURI,
)
from quant_brain.core.research_runtime import ResearchRetiredError


async def run_research(*args, **kwargs):
    """The old job contract is retired; never invoke an injected runtime."""
    raise ResearchRetiredError()
