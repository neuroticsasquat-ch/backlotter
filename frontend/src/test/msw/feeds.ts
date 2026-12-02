import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { Feed } from "@/api/types";

const base = env.apiBaseUrl;

/** One enabled feed whose last scheduled fetch succeeded. Override anything a test cares about. */
export function makeFeed(overrides: Partial<Feed> = {}): Feed {
  return {
    id: "feed-1",
    name: "Deadline",
    url: "https://deadline.com/feed/",
    enabled: true,
    last_fetched_at: "2026-11-30T10:00:00Z",
    last_fetch_status: "ok",
    last_fetch_error: null,
    last_succeeded_at: "2026-11-30T10:00:00Z",
    story_count: 0,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-30T10:00:00Z",
    ...overrides,
  };
}

/** A `GET /admin/feeds` handler answering a fixed list, in name order as the backend does. */
export function feedsHandler(items: Feed[]) {
  return http.get(`${base}/admin/feeds`, () => HttpResponse.json(items));
}
