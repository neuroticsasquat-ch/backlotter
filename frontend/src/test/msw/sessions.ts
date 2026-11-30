import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { AccountSession } from "@/api/types";

const base = env.apiBaseUrl;

export const UA_CHROME_MAC =
  "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
export const UA_SAFARI_IPHONE =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1";
export const UA_FIREFOX_WINDOWS =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0";

export function makeSession(overrides: Partial<AccountSession> = {}): AccountSession {
  return {
    id: "00000000-0000-4000-8000-000000000001",
    user_agent: UA_CHROME_MAC,
    ip: "203.0.113.7",
    created_at: "2026-11-01T12:00:00Z",
    last_seen_at: "2026-11-29T12:00:00Z",
    current: true,
    ...overrides,
  };
}

/**
 * `/me/sessions` over a list that the two DELETEs really change, so a test asserts that a
 * session was ended by watching its row go, the way the backend's answer would take it away.
 * The caller's own first, as AM-6 orders them. `ended` records the single-session DELETEs in
 * the order they arrived, `endedOthers` counts the bulk one.
 */
export function sessionsHandlers(initial: AccountSession[] = [makeSession()]) {
  let items = [...initial];
  const ended: string[] = [];
  let endedOthers = 0;

  const handlers = [
    http.get(`${base}/me/sessions`, () => HttpResponse.json({ items })),
    http.delete(`${base}/me/sessions`, () => {
      endedOthers += 1;
      items = items.filter((s) => s.current);
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete(`${base}/me/sessions/:id`, ({ params }) => {
      const target = items.find((s) => s.id === params.id);
      if (!target) return HttpResponse.json({ detail: "session_not_found" }, { status: 404 });
      if (target.current) {
        return HttpResponse.json({ detail: "current_session" }, { status: 409 });
      }
      ended.push(target.id);
      items = items.filter((s) => s.id !== target.id);
      return new HttpResponse(null, { status: 204 });
    }),
  ];

  return { handlers, ended, endedOthers: () => endedOthers, current: () => items };
}
