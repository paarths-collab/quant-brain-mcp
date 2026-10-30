# Original MCP server repair checks

Checked on 28 October 2026 against the existing authenticated `quant_brain.mcp.http` /
`src/quant_brain/mcp/server.py` workflow. These checks do not use the optional dashboard or
lightweight workbench server. Counts below are historical results for the checked
revision; the current public catalog contains 66 tools.

## Errors repaired

- All seven original backtests previously used close-derived signals at the
  same closing price. Signals now execute at the following bar's opening price,
  with positions marked at the close. Final-bar signals cannot execute.
- No-trade results could contain literal `"nan%"` strings. Undefined metrics
  now return JSON null, retaining normal formatting for available values.
- Short histories could raise opaque pandas-ta `NoneType` errors or report a
  misleading no-trade result without enough observations. Strategies now check
  the necessary indicator warm-up and execution bars. SMA crossovers require
  two defined slow-average observations and the next execution bar.
- Invalid lookbacks, RSI thresholds, missing/open-price columns, non-finite
  prices and inconsistent OHLC data are rejected before simulation.
- MACD Trend Follower now reports its correct strategy name.
- Direct strategy imports apply the existing server's 252-session annualization
  convention. The MCP server already used that convention before this repair.

Results include execution assumptions: next-bar opens, 0.1% per-order fees,
closing-price valuation and no modeled slippage. Historical results can differ
from earlier versions because the execution timing is now causal.

## Completed checks

| Check | Result |
| --- | --- |
| Full local suite | 1,237 passed, 21 optional integration skips |
| New original-strategy regression cases | 18 passed |
| Original HTTP server liveness and token rejection | Healthy; unauthenticated MCP requests return 401 |
| Real MCP initialization and discovery | 37 tools |
| Live original-server calls | 18 successful calls |
| Documented `scripts/dev/smoke_test.py --live` command | All six market-tool calls passed |

The live matrix covered US/NSE quotes, a company profile, all six indicator
groups, all seven original backtests, hypothetical trade sizing, a two-stock
watchlist and three-stock portfolio optimization. It used provider-returned
prices, not injected sample data. The trend check selected ADX, Aroon, CHOP,
PSAR and Vortex. An earlier default-group call correctly reported no available
ZigZag pivot in its recent window; that remains an explicit unavailable result,
not a fabricated value.

The full suite ran with `NUMBA_DISABLE_JIT=1`; live checks ran with normal JIT
settings. One existing upstream Pydantic settings warning remains. Skipped
tests require external filing files, disposable PostgreSQL or opt-in live data.
No paid research model, broker orders or alert delivery was exercised here.

## Reproduce and demonstrate

Follow [the local original-server setup](../ops/getting-started.md#run-the-original-mcp-server-locally).
In a second terminal configured with the same private client token:

```bash
python scripts/dev/smoke_test.py --live
```

To check the actual repairs offline:

```bash
python -m pytest -q tests/test_original_strategy_execution.py tests/test_macd_momentum.py
```

The live check has a nonzero exit status if authentication, protocol discovery,
provider access or any selected tool fails. It does not enable paid agent
research, and it does not treat the server's public health endpoint alone as
proof that market calculations work.
