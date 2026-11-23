"""Local-only smoke-test upstream. DEMO contains synthetic daily bars."""
import hashlib
import json
import os

import numpy as np
import pandas as pd
import uvicorn

token = os.environ["QUANT_TOKEN"]
if len(token) < 32:
    raise ValueError("Use a random demo token of at least 32 characters")
os.environ["MCP_API_KEYS"] = json.dumps({"demo": hashlib.sha256(token.encode()).hexdigest()})
from quant_brain.mcp import server
from quant_brain.mcp.http import app


def demo_prices(ticker, period):
    if (ticker, period) != ("DEMO", "2y"):
        return None, "Synthetic backend supports only DEMO over 2y"
    t = np.arange(504)
    close = 100 + t * 0.03 + 12 * np.sin(t / 22)
    opening = np.roll(close, 1)
    opening[0] = close[0]
    return pd.DataFrame({
        "Open": opening, "Close": close,
        "High": np.maximum(opening, close) + 1, "Low": np.minimum(opening, close) - 1,
    }, index=pd.bdate_range("2023-01-02", periods=len(t))), None


if __name__ == "__main__":
    server.fetch_data = demo_prices
    uvicorn.run(app, host="127.0.0.1", port=8000)
