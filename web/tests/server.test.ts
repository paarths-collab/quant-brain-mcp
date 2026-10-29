import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, writeFile, chmod, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { workspace, company, tools } from "../lib/server/routes";
import {
  loadConfig,
  BridgeError,
  timeoutForTool,
  operationFailure,
} from "../lib/server/mcp";

const host = "localhost:3000";
const get = (path: string, extra: Record<string, string> = {}) =>
  new Request(`http://${host}${path}`, { headers: { host, ...extra } });
const post = (payload: unknown, extra: Record<string, string> = {}) =>
  new Request(`http://${host}/api/tools`, {
    method: "POST",
    headers: {
      host,
      origin: `http://${host}`,
      "content-type": "application/json",
      ...extra,
    },
    body: JSON.stringify(payload),
  });
const calls: Array<[string, Record<string, unknown>]> = [];
const connect = async () => ({
  call: async (name: string, args: Record<string, unknown>) => {
    calls.push([name, args]);
    if (name === "search_companies")
      return {
        issuers: [{ entity_id: "US:0000000001", entity_name: "Synthetic" }],
        next_offset: null,
      };
    if (name === "list_theses")
      return {
        theses: [
          { entity_id: "US:0000000001", id: "a" },
          { entity_id: "US:0000000002", id: "b" },
        ],
      };
    return { ok: true };
  },
  close: async () => {},
});

test("workspace and company use scoped MCP results", async () => {
  calls.length = 0;
  const data = await (await workspace(get("/api/workspace"), connect)).json();
  assert.equal(data.connected, true);
  assert.equal(data.companies[0].entity_name, "Synthetic");
  const companyData = await (
    await company(
      get(
        "/api/company?entity_id=US%3A0000000001&as_of=2026-01-01T00%3A00%3A00Z",
      ),
      connect,
    )
  ).json();
  assert.deepEqual(
    companyData.theses.map((t: { id: string }) => t.id),
    ["a"],
  );
  assert.ok(
    calls.some(
      ([n, a]) =>
        n === "get_company_financials" && a.entity_id === "US:0000000001",
    ),
  );
});

test("writes require same origin, loopback host and an allowed operation", async () => {
  assert.equal(
    (
      await tools(
        post(
          { tool: "get_fact", arguments: {} },
          { origin: "http://evil.example" },
        ),
        connect,
      )
    ).status,
    403,
  );
  assert.equal(
    (
      await tools(
        post({ tool: "get_fact", arguments: {} }, { host: "evil.example" }),
        connect,
      )
    ).status,
    403,
  );
  assert.equal(
    (await tools(post({ tool: "start_research", arguments: {} }), connect))
      .status,
    400,
  );
  assert.equal(
    (
      await tools(
        post({ tool: "get_fact", arguments: { owner: "another" } }),
        connect,
      )
    ).status,
    400,
  );
  assert.equal(
    (
      await tools(
        post({ tool: "get_fact", arguments: { fact_id: "synthetic" } }),
        connect,
      )
    ).status,
    200,
  );
  assert.equal(
    (
      await tools(
        post(
          { tool: "get_fact", arguments: {} },
          { "content-length": "8388609" },
        ),
        connect,
      )
    ).status,
    413,
  );
  assert.equal(
    (
      await tools(
        post({
          tool: "get_fact",
          arguments: { fact_id: "x".repeat(8 * 1024 * 1024) },
        }),
        connect,
      )
    ).status,
    413,
  );
});

test("transport errors never expose raw exceptions", async () => {
  const failed = async () => {
    throw new Error("secret /private/path");
  };
  const response = await workspace(get("/api/workspace"), failed);
  const text = await response.text();
  assert.ok(!text.includes("secret"));
  assert.ok(!text.includes("/private/path"));
});

test("private generated configuration is loaded without executing shell", async () => {
  const dir = await mkdtemp(join(tmpdir(), "quant-web-test-"));
  const prevDir = process.env.QUANT_WEB_CONFIG_DIR,
    prevToken = process.env.QUANT_CLIENT_TOKEN,
    prevUrl = process.env.QUANT_MCP_URL;
  try {
    delete process.env.QUANT_CLIENT_TOKEN;
    delete process.env.QUANT_MCP_URL;
    process.env.QUANT_WEB_CONFIG_DIR = dir;
    await writeFile(
      join(dir, "research-desk.env"),
      "export QUANT_CLIENT_TOKEN='synthetic-token'\n",
      { mode: 0o600 },
    );
    assert.equal((await loadConfig()).token, "synthetic-token");
    process.env.QUANT_MCP_URL = "http://example.com/mcp";
    await assert.rejects(
      loadConfig,
      (e: unknown) =>
        e instanceof BridgeError && e.code === "invalid_configuration",
    );
    delete process.env.QUANT_MCP_URL;
    if (process.platform !== "win32") {
      await chmod(join(dir, "research-desk.env"), 0o644);
      await assert.rejects(loadConfig);
    }
  } finally {
    if (prevDir === undefined) delete process.env.QUANT_WEB_CONFIG_DIR;
    else process.env.QUANT_WEB_CONFIG_DIR = prevDir;
    if (prevToken === undefined) delete process.env.QUANT_CLIENT_TOKEN;
    else process.env.QUANT_CLIENT_TOKEN = prevToken;
    if (prevUrl === undefined) delete process.env.QUANT_MCP_URL;
    else process.env.QUANT_MCP_URL = prevUrl;
    await rm(dir, { recursive: true, force: true });
  }
});

test("real SDK HTTP transport sends bearer server-side and returns workspace", async () => {
  const { createServer } = await import("node:http");
  const { Server } = await import("@modelcontextprotocol/sdk/server/index.js");
  const { StreamableHTTPServerTransport } =
    await import("@modelcontextprotocol/sdk/server/streamableHttp.js");
  const { CallToolRequestSchema } =
    await import("@modelcontextprotocol/sdk/types.js");
  const seen: string[] = [];
  const http = createServer(async (req, res) => {
    seen.push(req.headers.authorization || "");
    const server = new Server(
      { name: "synthetic-test", version: "1.0" },
      { capabilities: { tools: {} } },
    );
    server.setRequestHandler(CallToolRequestSchema, async (request) =>
      request.params.name === "sync_company_filings"
        ? {
            isError: true,
            content: [{ type: "text", text: "synthetic failure" }],
          }
        : request.params.name === "get_fact"
          ? {
              content: [
                {
                  type: "text",
                  text: JSON.stringify({
                    error:
                      "secret synthetic-test-token /private/path user@example.com",
                    code:
                      request.params.arguments?.fact_id === "unknown"
                        ? "unexpected_code"
                        : "source_permission_required",
                  }),
                },
              ],
            }
          : {
              content: [
                {
                  type: "text",
                  text: JSON.stringify(
                    request.params.name === "search_companies"
                      ? {
                          issuers: [
                            { entity_id: "SYN:1", entity_name: "Synthetic" },
                          ],
                          next_offset: null,
                        }
                      : { status: "healthy" },
                  ),
                },
              ],
            },
    );
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined,
    });
    await server.connect(transport);
    await transport.handleRequest(req, res);
  });
  await new Promise<void>((resolve, reject) => {
    http.once("error", reject);
    http.listen(0, "127.0.0.1", resolve);
  });
  const address = http.address();
  if (!address || typeof address === "string") throw new Error("listen failed");
  const previousToken = process.env.QUANT_CLIENT_TOKEN,
    previousUrl = process.env.QUANT_MCP_URL;
  process.env.QUANT_CLIENT_TOKEN = "synthetic-test-token";
  process.env.QUANT_MCP_URL = `http://127.0.0.1:${address.port}/mcp`;
  try {
    const response = await workspace(get("/api/workspace"));
    const data = await response.json();
    assert.equal(data.connected, true);
    assert.equal(data.companies[0].entity_name, "Synthetic");
    assert.ok(
      seen.length >= 2 &&
        seen.every((v) => v === "Bearer synthetic-test-token"),
    );
    assert.ok(!JSON.stringify(data).includes("synthetic-test-token"));
    const failed = await tools(
      post({ tool: "sync_company_filings", arguments: { entity_id: "SYN:1" } }),
    );
    assert.equal(failed.status, 502);
    assert.equal((await failed.json()).error.code, "outcome_uncertain");
    const known = await tools(
      post({ tool: "get_fact", arguments: { fact_id: "synthetic" } }),
    );
    const knownBody = await known.json();
    assert.equal(knownBody.code, "source_permission_required");
    assert.match(knownBody.error, /Allow source retrieval/);
    assert.doesNotMatch(
      JSON.stringify(knownBody),
      /synthetic-test-token|private\/path|user@example.com/,
    );
    const unknown = await tools(
      post({ tool: "get_fact", arguments: { fact_id: "unknown" } }),
    );
    assert.deepEqual(await unknown.json(), {
      error: "The operation did not complete.",
      code: "operation_failed",
    });
  } finally {
    if (previousToken === undefined) delete process.env.QUANT_CLIENT_TOKEN;
    else process.env.QUANT_CLIENT_TOKEN = previousToken;
    if (previousUrl === undefined) delete process.env.QUANT_MCP_URL;
    else process.env.QUANT_MCP_URL = previousUrl;
    await new Promise<void>((resolve) => http.close(() => resolve()));
  }
});

test("long filing operations receive bounded budgets and interrupted writes warn of uncertain outcome", () => {
  assert.equal(timeoutForTool("sync_company_filings"), 210000);
  assert.equal(timeoutForTool("preprocess_filing"), 90000);
  assert.equal(timeoutForTool("poll_filing_watches"), 600000);
  assert.equal(
    operationFailure("sync_company_filings").code,
    "outcome_uncertain",
  );
  assert.match(
    operationFailure("sync_company_filings").message,
    /uncertain.*Refresh/,
  );
  assert.equal(
    operationFailure("get_company_financials").code,
    "tool_unavailable",
  );
});

test("Next internal localhost URL accepts actual loopback host and origin but rejects spoofing", async () => {
  const request = (host: string, origin: string) =>
    new Request("http://localhost:3000/api/tools", {
      method: "POST",
      headers: { host, origin, "content-type": "application/json" },
      body: JSON.stringify({
        tool: "get_fact",
        arguments: { fact_id: "sample" },
      }),
    });
  assert.equal(
    (await tools(request("127.0.0.1:3000", "http://127.0.0.1:3000"), connect))
      .status,
    200,
  );
  assert.equal(
    (await tools(request("127.0.0.1:3000", "http://evil.example"), connect))
      .status,
    403,
  );
  assert.equal(
    (
      await tools(
        request("evil.example:3000", "http://evil.example:3000"),
        connect,
      )
    ).status,
    403,
  );
  assert.equal(
    (await tools(request("127.0.0.1:3001", "http://127.0.0.1:3001"), connect))
      .status,
    403,
  );
});

test("workspace follows bounded catalog pagination and rejects malformed offsets", async () => {
  const offsets: number[] = [];
  const pageConnect = async () => ({
    call: async (name: string, args: Record<string, unknown>) => {
      if (name !== "search_companies") return { ok: true };
      offsets.push(args.offset as number);
      return args.offset === 0
        ? {
            issuers: Array.from({ length: 100 }, (_, i) => ({
              entity_id: `US:${i}`,
            })),
            next_offset: 100,
          }
        : { issuers: [{ entity_id: "US:100" }], next_offset: null };
    },
    close: async () => {},
  });
  const result = await (
    await workspace(get("/api/workspace"), pageConnect)
  ).json();
  assert.equal(result.companies.length, 101);
  assert.deepEqual(offsets, [0, 100]);
  let repeats = 0;
  const repeated = async () => ({
    call: async () => {
      repeats++;
      return {
        issuers: Array(100).fill({ entity_id: "synthetic" }),
        next_offset: 100,
      };
    },
    close: async () => {},
  });
  const repeatResult = await (
    await workspace(get("/api/workspace"), repeated)
  ).json();
  assert.equal(repeatResult.connected, false);
  assert.deepEqual(repeatResult.companies, []);
  assert.equal(repeats, 2);
  for (const bad of [0, "100", 200, undefined]) {
    let count = 0;
    const invalid = async () => ({
      call: async () => {
        count++;
        return {
          issuers: Array(100).fill({ entity_id: "synthetic" }),
          next_offset: bad,
        };
      },
      close: async () => {},
    });
    const response = await (
      await workspace(get("/api/workspace"), invalid)
    ).json();
    assert.equal(response.connected, false);
    assert.deepEqual(response.companies, []);
    assert.equal(count, 1);
  }
});
