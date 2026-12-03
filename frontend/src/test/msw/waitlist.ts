import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { WaitlistMembership } from "@/api/types";

const url = `${env.apiBaseUrl}/me/waitlist`;

export const JOINED_AT = "2026-11-30T12:00:00Z";

/**
 * `/me/waitlist` over a membership that the two writes really change, so a test that joins
 * on one page and reads on another sees what the backend would answer (WL-12). `joinStatus`
 * and `leaveStatus` make the write fail with `detail` instead, leaving the membership as it
 * was. `calls` counts each method, so a test can tell a cache hit from a refetch.
 */
export function myWaitlistHandlers(
  opts: {
    joined?: boolean;
    joinStatus?: number;
    leaveStatus?: number;
    detail?: string;
  } = {},
) {
  let joinedAt: string | null = opts.joined ? JOINED_AT : null;
  const calls = { get: 0, put: 0, delete: 0, csrf: [] as (string | null)[] };
  const failure = (status: number) =>
    HttpResponse.json({ detail: opts.detail ?? "internal_error" }, { status });
  const handlers = [
    http.get(url, () => {
      calls.get += 1;
      return HttpResponse.json<WaitlistMembership>({ joined_at: joinedAt });
    }),
    http.put(url, ({ request }) => {
      calls.put += 1;
      calls.csrf.push(request.headers.get("X-CSRF-Token"));
      if (opts.joinStatus) return failure(opts.joinStatus);
      joinedAt ??= JOINED_AT;
      return HttpResponse.json<WaitlistMembership>({ joined_at: joinedAt });
    }),
    http.delete(url, ({ request }) => {
      calls.delete += 1;
      calls.csrf.push(request.headers.get("X-CSRF-Token"));
      if (opts.leaveStatus) return failure(opts.leaveStatus);
      joinedAt = null;
      return new HttpResponse(null, { status: 204 });
    }),
  ];
  return { handlers, calls };
}
