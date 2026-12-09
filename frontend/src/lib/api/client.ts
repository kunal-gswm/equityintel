export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

export class ApiClientError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiClientError";
    this.status = status;
    this.detail = detail;
  }

  get isValidationError(): boolean {
    return this.status === 422;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isNetworkError(): boolean {
    return this.status === 0;
  }
}

export function extractApiErrorMessage(payload: unknown, status: number): string {
  if (typeof payload === "object" && payload !== null && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((item) => {
          if (typeof item === "object" && item !== null && "msg" in item) {
            const loc =
              "loc" in item && Array.isArray((item as { loc: unknown }).loc)
                ? (item as { loc: unknown[] }).loc.join(".")
                : "";
            const msg = String((item as { msg: unknown }).msg);
            return loc ? `${loc}: ${msg}` : msg;
          }
          return String(item);
        })
        .join("; ");
    }
  }
  return `Request failed with HTTP ${status}`;
}

export async function apiRequestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  let response: Response;
  try {
    response = await fetch(url, {
      cache: "no-store",
      ...init,
      headers: {
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        ...(init.headers ?? {}),
      },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    const message =
      err instanceof Error ? err.message : "Network error reaching backend API";
    throw new ApiClientError(0, message);
  }

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    throw new ApiClientError(
      response.status,
      extractApiErrorMessage(payload, response.status),
    );
  }

  return (await response.json()) as T;
}

function sanitizeDownloadFilename(raw: string, fallbackFilename: string): string {
  const leaf = raw
    .trim()
    .replace(/^["']|["']$/g, "")
    .split(/[/\\]/)
    .pop();
  if (!leaf) {
    return fallbackFilename;
  }
  const cleaned = leaf.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._]+|[._]+$/g, "");
  if (!cleaned || cleaned.includes("..")) {
    return fallbackFilename;
  }
  return cleaned;
}

export function extractFilenameFromContentDisposition(
  headerValue: string | null,
  fallbackFilename: string,
): string {
  if (!headerValue) {
    return fallbackFilename;
  }
  const utfMatch = headerValue.match(/filename\*=UTF-8''([^;]+)/i);
  if (utfMatch?.[1]) {
    try {
      const decoded = decodeURIComponent(utfMatch[1].trim().replace(/^["']|["']$/g, ""));
      return sanitizeDownloadFilename(decoded, fallbackFilename);
    } catch {
      return fallbackFilename;
    }
  }
  const basicMatch = headerValue.match(/filename=([^;]+)/i);
  if (basicMatch?.[1]) {
    return sanitizeDownloadFilename(basicMatch[1], fallbackFilename);
  }
  return fallbackFilename;
}
