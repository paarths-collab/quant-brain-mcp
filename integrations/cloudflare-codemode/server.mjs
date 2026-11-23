import { DynamicWorkerExecutor } from "@cloudflare/codemode";
import { codeMcpServer } from "@cloudflare/codemode/mcp";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { WebStandardStreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp.js";
import { z } from "zod";

const strategies = {
  backtest_sma_crossover: "Backtest a 50/200-day simple moving average crossover.",
  backtest_rsi_mean_reversion: "Backtest 14-day RSI mean reversion with 30/70 thresholds.",
};

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== "/mcp") return new Response(null, { status: 404 });
    const authorization = request.headers.get("authorization");
    if (!/^Bearer \S+$/i.test(authorization ?? "")) return new Response(null, { status: 401 });
    const url = new URL(env.QUANT_MCP_URL);
    if (url.protocol !== "https:" && !(url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname))) {
      return new Response("Invalid upstream configuration", { status: 503 });
    }

    const client = new Client({ name: "quant-brain-adapter", version: "1.0.0" });
    try {
      await client.connect(new StreamableHTTPClientTransport(url, {
        requestInit: { headers: { Authorization: authorization }, redirect: "manual" },
      }));
      const upstream = new McpServer({ name: "quant-brain-backtests", version: "1.0.0" });
      for (const [name, description] of Object.entries(strategies)) {
        upstream.registerTool(name, {
          description,
          inputSchema: { ticker: z.string().trim().min(1).max(32), period: z.enum(["1y", "2y", "5y", "10y"]) },
        }, (args) => client.callTool({ name, arguments: args }));
      }
      const server = await codeMcpServer({
        server: upstream,
        description: "Use Quant Brain to backtest or compare SMA crossover and RSI mean reversion on historical bars. For the offline demo use ticker DEMO and period 2y. Submit an async JavaScript arrow function. {{types}} {{example}}",
        executor: new DynamicWorkerExecutor({ loader: env.LOADER, globalOutbound: null, timeout: 55000 }),
      });
      const transport = new WebStandardStreamableHTTPServerTransport({
        sessionIdGenerator: undefined, enableJsonResponse: true,
      });
      await server.connect(transport);
      return await transport.handleRequest(request);
    } catch (error) {
      const status = [401, 403].includes(error.code) ? error.code : 502;
      return new Response("Quant Brain connection failed", { status });
    } finally {
      await client.close();
    }
  },
};
