import type { ApiError } from "@/api/client";

/** The `detail` string the API puts on every error body it raises deliberately. */
export function detailOf(err: ApiError): string | null {
  const body = err.body;
  if (body && typeof body === "object" && "detail" in body && typeof body.detail === "string") {
    return body.detail;
  }
  return null;
}

/** `retry_after` off a 429 body, rendered the way a person would say it ("in 2 minutes"). */
export function retryHint(err: ApiError): string {
  const body = err.body;
  const seconds =
    body &&
    typeof body === "object" &&
    "retry_after" in body &&
    typeof body.retry_after === "number"
      ? body.retry_after
      : null;
  if (seconds === null) return "in a little while";
  if (seconds < 60) return `in ${seconds} second${seconds === 1 ? "" : "s"}`;
  const minutes = Math.ceil(seconds / 60);
  return `in ${minutes} minute${minutes === 1 ? "" : "s"}`;
}
