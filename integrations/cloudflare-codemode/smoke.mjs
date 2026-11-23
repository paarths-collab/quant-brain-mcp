import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";

if (!process.env.QUANT_TOKEN) throw new Error("Set QUANT_TOKEN to your local MCP bearer token");
const client = new Client({ name: "quant-smoke", version: "1.0.0" });
try {
  await client.connect(new StreamableHTTPClientTransport(new URL("http://127.0.0.1:18788/mcp"), {
    requestInit: { headers: { Authorization: `Bearer ${process.env.QUANT_TOKEN}` } },
  }));
  const { tools } = await client.listTools();
  if (!tools.some(tool => tool.name === "code")) throw new Error("Missing Code Mode tool");
  const result = await client.callTool({ name: "code", arguments: {
    code: `async () => Promise.all([
      codemode.backtest_sma_crossover({ticker:"DEMO", period:"2y"}),
      codemode.backtest_rsi_mean_reversion({ticker:"DEMO", period:"2y"})
    ])`,
  }});
  if (result.isError) throw new Error(result.content[0].text);
  const rows = JSON.parse(result.content[0].text);
  if (rows.length !== 2 || rows.some(row => row.error || !row.execution || row.total_return == null)) {
    throw new Error("Incomplete backtest results: " + JSON.stringify(rows));
  }
  console.log("DEMO · 504 synthetic daily bars");
  console.table(rows.map(({ strategy_name, total_return, max_drawdown, win_rate }) =>
    ({ strategy_name, total_return, max_drawdown, win_rate })));
} finally {
  await client.close();
}
