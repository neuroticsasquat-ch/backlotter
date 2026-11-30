import { env } from "@/env";

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

let _csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  _csrfToken = token;
}

export function getCsrfToken(): string | null {
  return _csrfToken;
}

/** The request half both readers share: credentials, CSRF, the JSON content type, and an
 *  `ApiError` for any non-2xx. Answers the raw response, for the caller to read as it needs. */
async function send(path: string, init?: RequestInit): Promise<Response> {
  const method = (init?.method ?? "GET").toUpperCase();
  const headers = new Headers({ Accept: "application/json", ...(init?.headers ?? {}) });

  if (method !== "GET" && method !== "HEAD") {
    if (_csrfToken) headers.set("X-CSRF-Token", _csrfToken);
  }

  // A `FormData` body is the one case where the header must be left alone: the runtime
  // writes `multipart/form-data` with the boundary it generated, and stamping
  // `application/json` over it hands the server a body it cannot split (the Letterboxd
  // upload, NEU-1358).
  if (init?.body && !headers.has("Content-Type") && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${env.apiBaseUrl}${path}`, {
    ...init,
    method,
    credentials: "include",
    headers,
  });

  if (!res.ok) {
    let body: unknown = null;
    let message = `Request failed with status ${res.status}`;
    try {
      body = await res.json();
      if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
        message = body.detail;
      }
    } catch {
      // non-JSON body; keep generic message
    }
    throw new ApiError(res.status, message, body);
  }
  return res;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await send(path, init);
  // 204 and 205 are explicitly no-content; many of our 202 endpoints return
  // no body either. Avoid `res.json()` on those — empty-body parses throw.
  if (res.status === 204 || res.status === 205) return undefined as T;
  const text = await res.text();
  if (text.length === 0) return undefined as T;
  return JSON.parse(text) as T;
}

/** `apiFetch` for a route that answers a document rather than JSON — the admin digest preview's
 *  `text/html` or `text/plain` part. Errors still arrive as JSON and still throw `ApiError`. */
export async function apiFetchText(path: string, init?: RequestInit): Promise<string> {
  const res = await send(path, init);
  return res.text();
}

/** A file the API answered, ready to save: its bytes, and the name `Content-Disposition` gave
 *  it, or null when the header is missing or names none. */
export interface ApiFile {
  blob: Blob;
  filename: string | null;
}

/** `apiFetch` for a route that answers a file to save rather than data to read — the account's
 *  data export (AM-10). Errors still arrive as JSON and still throw `ApiError`. The header is
 *  readable from this origin only because the API's CORS exposes it. */
export async function apiFetchFile(path: string, init?: RequestInit): Promise<ApiFile> {
  const res = await send(path, init);
  return {
    blob: await res.blob(),
    filename: filenameFromContentDisposition(res.headers.get("Content-Disposition")),
  };
}

/** The `filename` parameter of a `Content-Disposition` header, quoted or bare. The API names
 *  its files in ASCII, so the RFC 5987 `filename*` form is not read. */
export function filenameFromContentDisposition(header: string | null): string | null {
  if (!header) return null;
  const match = /(?:^|;)\s*filename\s*=\s*(?:"([^"]*)"|([^;\s]+))/i.exec(header);
  const name = match?.[1] ?? match?.[2];
  return name ? name : null;
}
