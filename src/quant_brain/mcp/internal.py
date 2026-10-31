"""Retired internal model bridge: no tools and no executable HTTP endpoint."""
from mcp.server.fastmcp import FastMCP

# Preserve import compatibility without importing the public server/catalog or
# installing authentication, model transports, or executable tools.
internal_mcp = FastMCP("quant-brain-internal-retired")


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    elif scope["type"] == "http":
        await send({"type": "http.response.start", "status": 410,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": b'{"error":"legacy_runtime_retired"}'})
    elif scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
