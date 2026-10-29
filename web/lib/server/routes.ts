import "server-only";
import { BridgeError, connectMcp, loadConfig, type ToolCaller } from "./mcp";
type Connect = () => Promise<{ call: ToolCaller; close: () => Promise<void> }>;
const ALLOWED = new Set([
  "get_company_financials",
  "ingest_company_filings",
  "sync_company_filings",
  "configure_filing_sources",
  "get_filing_source_status",
  "get_filing_original",
  "watch_company_filings",
  "poll_filing_watches",
  "list_filing_watches",
  "create_thesis",
  "evaluate_thesis",
  "get_thesis",
  "list_theses",
  "record_fact",
  "get_fact",
  "compare_periods",
  "calculate_metric",
  "screen_companies",
  "compare_peers",
  "valuation_scenarios",
  "record_guidance",
  "review_guidance",
  "configure_filing_feed",
  "list_filing_feeds",
  "discover_company_filings",
  "register_companies",
  "search_companies",
  "lookup_listed_companies",
  "screen_universe",
  "preprocess_filing",
  "get_preprocessed_filing",
  "ingest_preprocessed_filing",
  "inspect_filing",
  "analyze_filings",
  "review_filing_earnings",
  "get_system_status",
]);
const MAX_BODY = 8 * 1024 * 1024;
function json(body: unknown, status = 200) {
  return Response.json(body, {
    status,
    headers: {
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
function err(e: unknown) {
  return e instanceof BridgeError
    ? { code: e.code, message: e.message }
    : { code: "unavailable", message: "The MCP server could not be reached." };
}
function valid(req: Request, post = false) {
  try {
    const url = new URL(req.url),
      host = req.headers.get("host");
    if (
      !host ||
      !["http:", "https:"].includes(url.protocol) ||
      !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)
    )
      return false;
    const actual = new URL(`${url.protocol}//${host}`);
    if (
      actual.username ||
      actual.password ||
      actual.pathname !== "/" ||
      actual.search ||
      actual.hash ||
      !["localhost", "127.0.0.1", "[::1]"].includes(actual.hostname) ||
      actual.host.toLowerCase() !== host.toLowerCase() ||
      actual.port !== url.port ||
      (req.headers.get("x-forwarded-host") &&
        req.headers.get("x-forwarded-host")!.toLowerCase() !==
          host.toLowerCase()) ||
      req.headers.has("forwarded")
    )
      return false;
    const origin = req.headers.get("origin");
    return post
      ? origin === actual.origin &&
          (req.headers.get("content-type") || "").split(";")[0].trim() ===
            "application/json"
      : !origin || origin === actual.origin;
  } catch {
    return false;
  }
}
async function use<T>(connect: Connect, fn: (call: ToolCaller) => Promise<T>) {
  const c = await connect();
  try {
    return await fn(c.call);
  } finally {
    await c.close().catch(() => {});
  }
}
export async function workspace(req: Request, connect: Connect = connectMcp) {
  if (!valid(req))
    return json(
      {
        configured: false,
        connected: false,
        companies: [],
        error: { code: "forbidden", message: "Invalid local request." },
      },
      403,
    );
  try {
    return await use(connect, async (call) => {
      const companies: unknown[] = [];
      let offset = 0;
      for (let page = 0; page < 5; page++) {
        const data = await call("search_companies", { limit: 100, offset });
        if (
          data.error ||
          !Array.isArray(data.issuers) ||
          data.issuers.length > 100 ||
          (data.next_offset !== null &&
            (!Number.isInteger(data.next_offset) ||
              data.next_offset !== offset + 100 ||
              data.issuers.length !== 100 ||
              page === 4))
        ) {
          throw new BridgeError(
            "tool_unavailable",
            "The company catalog is unavailable or its pagination is invalid.",
          );
        }
        companies.push(...data.issuers);
        if (data.next_offset === null) break;
        offset = data.next_offset as number;
      }
      let system: unknown;
      try {
        system = await call("get_system_status", {});
      } catch {
        /* optional */
      }
      return json({
        configured: true,
        connected: true,
        companies,
        ...(system ? { system } : {}),
      });
    });
  } catch (e) {
    let configured = false;
    try {
      await loadConfig();
      configured = true;
    } catch {
      /* unavailable */
    }
    return json({ configured, connected: false, companies: [], error: err(e) });
  }
}
export async function company(req: Request, connect: Connect = connectMcp) {
  if (!valid(req))
    return json(
      { error: { code: "forbidden", message: "Invalid local request." } },
      403,
    );
  const url = new URL(req.url),
    entity = url.searchParams.get("entity_id"),
    asOf = url.searchParams.get("as_of") || new Date().toISOString(),
    basis = url.searchParams.get("basis") || "consolidated",
    currency = url.searchParams.get("currency");
  if (
    !entity ||
    entity.length > 100 ||
    asOf.length > 100 ||
    basis.length > 40 ||
    (currency && currency.length > 20)
  )
    return json(
      {
        error: {
          code: "invalid_request",
          message: "Invalid company parameters.",
        },
      },
      400,
    );
  try {
    return json(
      await use(connect, async (call) => {
        const [financials, sourceStatus, list] = await Promise.all([
          call("get_company_financials", {
            entity_id: entity,
            as_of: asOf,
            basis,
            ...(currency ? { currency } : {}),
          }),
          call("get_filing_source_status", { entity_id: entity }),
          call("list_theses", { limit: 100 }),
        ]);
        if (financials.error || sourceStatus.error || list.error)
          throw new BridgeError(
            "tool_unavailable",
            "Company data could not be loaded.",
          );
        return {
          financials,
          sourceStatus,
          theses: Array.isArray(list.theses)
            ? list.theses.filter((t: any) => t?.entity_id === entity)
            : [],
        };
      }),
    );
  } catch (e) {
    return json({ error: err(e) }, 502);
  }
}
async function body(req: Request) {
  const declared = req.headers.get("content-length");
  if (declared && (!/^\d+$/.test(declared) || Number(declared) > MAX_BODY))
    throw new BridgeError("too_large", "Request is too large.");
  if (!req.body)
    throw new BridgeError("invalid_request", "A JSON body is required.");
  const reader = req.body.getReader(),
    parts: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > MAX_BODY) {
        await reader.cancel();
        throw new BridgeError("too_large", "Request is too large.");
      }
      parts.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) {
    bytes.set(part, offset);
    offset += part.length;
  }
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw new BridgeError("invalid_request", "A valid JSON body is required.");
  }
}
export async function tools(req: Request, connect: Connect = connectMcp) {
  if (!valid(req, true))
    return json(
      { error: { code: "forbidden", message: "Invalid local request." } },
      403,
    );
  try {
    const data = await body(req);
    if (
      !data ||
      typeof data !== "object" ||
      Array.isArray(data) ||
      Object.keys(data).some((k) => !["tool", "arguments"].includes(k)) ||
      typeof data.tool !== "string" ||
      !ALLOWED.has(data.tool) ||
      !data.arguments ||
      typeof data.arguments !== "object" ||
      Array.isArray(data.arguments) ||
      Object.hasOwn(data.arguments, "owner")
    )
      throw new BridgeError(
        "invalid_request",
        "Unsupported tool or arguments.",
      );
    return json(await use(connect, (call) => call(data.tool, data.arguments)));
  } catch (e) {
    const error = err(e);
    return json(
      { error },
      error.code === "too_large"
        ? 413
        : error.code === "invalid_request"
          ? 400
          : 502,
    );
  }
}
