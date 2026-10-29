export class ApiError extends Error {
  constructor(
    message: string,
    public code = "request_failed",
  ) {
    super(message);
    this.name = "ApiError";
  }
}
export async function requestJson<T>(
  url: string,
  init?: RequestInit,
): Promise<T> {
  const response = await fetch(url, {
    ...init,
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  let body;
  try {
    body = await response.json();
  } catch {
    throw new ApiError("The server returned an unreadable response.");
  }
  if (!response.ok || (body?.error && !("configured" in body))) {
    const message =
      typeof body.error === "string" ? body.error : body.error?.message;
    throw new ApiError(
      message || "The request could not be completed. Please try again.",
      body.code || body.error?.code,
    );
  }
  return body as T;
}
export async function callTool<T = Record<string, unknown>>(
  tool: string,
  args: Record<string, unknown>,
): Promise<T> {
  return requestJson<T>("/api/tools", {
    method: "POST",
    body: JSON.stringify({ tool, arguments: args }),
  });
}
