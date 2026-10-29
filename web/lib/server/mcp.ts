import "server-only";
import { readFile, lstat } from "node:fs/promises";
import path from "node:path";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";

const CONNECT_TIMEOUT = 30000;
const MAX_REQUEST_TIMEOUT = 600000;
const MUTATING = new Set([
  "ingest_company_filings",
  "sync_company_filings",
  "configure_filing_sources",
  "watch_company_filings",
  "poll_filing_watches",
  "create_thesis",
  "evaluate_thesis",
  "record_fact",
  "calculate_metric",
  "compare_periods",
  "record_guidance",
  "configure_filing_feed",
  "discover_company_filings",
  "register_companies",
  "lookup_listed_companies",
  "preprocess_filing",
  "ingest_preprocessed_filing",
  "analyze_filings",
  "review_filing_earnings",
]);
export function timeoutForTool(name: string): number {
  if (name === "poll_filing_watches") return 600000; // up to three 180-second checks
  if (name === "ingest_company_filings") return 360000; // up to three documents
  if (name === "sync_company_filings") return 210000;
  if (name === "preprocess_filing" || name === "ingest_preprocessed_filing")
    return 90000;
  return 60000;
}
export function operationFailure(name: string): BridgeError {
  return MUTATING.has(name)
    ? new BridgeError(
        "outcome_uncertain",
        "Outcome may be uncertain. Refresh source/thesis state before retrying.",
      )
    : new BridgeError(
        "tool_unavailable",
        "The requested MCP operation did not complete.",
      );
}
const ERROR_MESSAGES: Record<string, string> = Object.freeze({
  source_permission_required:
    "Allow source retrieval for this issuer before fetching filings.",
  sec_identification_required:
    "Configure your installation’s SEC identification contact before SEC requests.",
  feature_disabled: "This feature is disabled in the server configuration.",
  read_only:
    "The server is in read-only mode; this operation changes stored data.",
  read_only_mode:
    "The server is in read-only mode; this operation changes stored data.",
  archive_capacity_exceeded:
    "The local filing archive is full. Review archive usage and storage settings.",
  provider_unavailable:
    "The filing source is unavailable. Inspect source health and retry when it is available.",
  provider_auth_failed:
    "The filing source denied access. Inspect source health before retrying.",
  provider_rate_limited:
    "The filing source is rate-limiting requests. Wait and inspect source health before retrying.",
  authentication_required:
    "The MCP server rejected authentication. Check the private server configuration.",
  insufficient_evidence:
    "There is not enough supported evidence for this operation. Review the source and inputs.",
  invalid_input:
    "Some inputs are invalid. Check the selected issuer, dates, units and required fields.",
  pdf_processing_disabled:
    "PDF processing is disabled in the server configuration.",
  storage_unavailable:
    "Research storage is unavailable or unreadable. Check local storage health.",
});
export type ToolResult = Record<string, unknown>;
export type ToolCaller = (
  tool: string,
  args: Record<string, unknown>,
) => Promise<ToolResult>;

export class BridgeError extends Error {
  constructor(
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

export async function loadConfig() {
  let token = process.env.QUANT_CLIENT_TOKEN;
  if (!token) {
    const dir =
      process.env.QUANT_WEB_CONFIG_DIR ||
      path.resolve(process.cwd(), "..", ".quant-brain");
    const file = path.join(dir, "research-desk.env");
    try {
      const info = await lstat(file);
      if (
        !info.isFile() ||
        info.isSymbolicLink() ||
        info.size > 65536 ||
        (process.platform !== "win32" && (info.mode & 0o077) !== 0)
      )
        throw new Error();
      const data = await readFile(file, "utf8");
      const matches = [
        ...data.matchAll(
          /^export QUANT_CLIENT_TOKEN=(?:'([^'\r\n]*)'|([A-Za-z0-9_-]+))\s*$/gm,
        ),
      ];
      if (matches.length !== 1) throw new Error();
      token = matches[0][1] ?? matches[0][2];
    } catch {
      throw new BridgeError(
        "not_configured",
        "Private MCP credentials are unavailable.",
      );
    }
  }
  if (!token || token.length > 1024 || /[\r\n]/.test(token))
    throw new BridgeError(
      "not_configured",
      "Private MCP credentials are unavailable.",
    );
  let url: URL;
  try {
    url = new URL(process.env.QUANT_MCP_URL || "http://127.0.0.1:8000/mcp");
    const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
    if (
      (url.protocol !== "https:" && !(url.protocol === "http:" && loopback)) ||
      url.username ||
      url.password ||
      url.search ||
      url.hash
    )
      throw new Error();
  } catch {
    throw new BridgeError(
      "invalid_configuration",
      "The MCP endpoint configuration is invalid.",
    );
  }
  return { token, url };
}

export async function connectMcp(): Promise<{
  call: ToolCaller;
  close: () => Promise<void>;
}> {
  const { token, url } = await loadConfig();
  const transport = new StreamableHTTPClientTransport(url, {
    requestInit: { headers: { Authorization: `Bearer ${token}` } },
    fetch: (input, init) =>
      fetch(input, {
        ...init,
        redirect: "error",
        signal: init?.signal
          ? AbortSignal.any([
              init.signal,
              AbortSignal.timeout(MAX_REQUEST_TIMEOUT),
            ])
          : AbortSignal.timeout(MAX_REQUEST_TIMEOUT),
      }),
  });
  const client = new Client({ name: "quant-brain-web", version: "1.0.0" });
  try {
    await client.connect(transport, { timeout: CONNECT_TIMEOUT });
  } catch {
    await client.close().catch(() => {});
    throw new BridgeError(
      "unavailable",
      "The MCP server could not be reached.",
    );
  }
  return {
    call: async (name, args) => {
      try {
        const response = await client.callTool(
          { name, arguments: args },
          undefined,
          { timeout: timeoutForTool(name) },
        );
        if (response.isError) throw new Error();
        let value: unknown = response.structuredContent;
        if (!value) {
          const content = response.content;
          if (!Array.isArray(content)) throw new Error();
          const first = content.find((item: any) => item.type === "text");
          if (!first || typeof first.text !== "string") throw new Error();
          value = JSON.parse(first.text);
        }
        if (!value || typeof value !== "object" || Array.isArray(value))
          throw new Error();
        const result = value as Record<string, unknown>;
        if (typeof result.error === "string") {
          const code =
            typeof result.code === "string" &&
            Object.hasOwn(ERROR_MESSAGES, result.code)
              ? result.code
              : "operation_failed";
          return {
            error: ERROR_MESSAGES[code] ?? "The operation did not complete.",
            code,
          };
        }
        return sanitize(result, token) as ToolResult;
      } catch {
        throw operationFailure(name);
      }
    },
    close: async () => {
      await client.close();
    },
  };
}

function sanitize(value: unknown, token: string): unknown {
  if (typeof value === "string") {
    return value
      .replaceAll(token, "[redacted]")
      .replace(/\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/gi, "[redacted]")
      .replace(
        /(^|\s)(?:\/(?:[\w.~-]+\/)+[\w.~-]+|[A-Za-z]:\\(?:[^\s\\]+\\)+[^\s]*)/g,
        "$1[path]",
      );
  }
  if (Array.isArray(value)) return value.map((v) => sanitize(v, token));
  if (value && typeof value === "object")
    return Object.fromEntries(
      Object.entries(value).map(([k, v]) => [
        k,
        k === "error" && typeof v === "string"
          ? "The operation did not complete."
          : sanitize(v, token),
      ]),
    );
  return value;
}
