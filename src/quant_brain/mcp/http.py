from quant_brain.mcp.server import mcp
from quant_brain.core.http_security import SecureMCPMiddleware
from quant_brain.core.research_service import ResearchLifecycle

# Authenticated public MCP accepts bounded filing uploads (about 6 MiB raw after
# base64), while the generic and internal middleware retain their 1 MiB default.
# Admission still bounds concurrent body readers before any JSON parsing.
PUBLIC_BODY_BYTES = 8 * 1024 * 1024


def create_app():
    return ResearchLifecycle(SecureMCPMiddleware(
        mcp.streamable_http_app(), max_body_bytes=PUBLIC_BODY_BYTES,
    ))


app = create_app()


def main():
    """Run the authenticated, provider-independent HTTP application."""
    import os
    import uvicorn

    uvicorn.run("quant_brain.mcp.http:app", host=os.getenv("HOST", "127.0.0.1"),
                port=int(os.getenv("PORT", "8000")), workers=1)


if __name__ == "__main__":
    main()
