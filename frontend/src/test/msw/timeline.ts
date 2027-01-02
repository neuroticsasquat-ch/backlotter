import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { FeedDayItem, FeedDayResponse } from "@/api/types";

const base = env.apiBaseUrl;

/** A `/me/timeline` handler that pages over a fixed list of day items, so a test can click
 *  "View more" and get the next slice back rather than the same one twice. `total` is a count
 *  of *days*, matching the backend's grouped contract (NEU-1351) and what the page compares
 *  its group count against. `onRequest` sees each request's query, for a test asserting on the
 *  paging the page asked for. */
export function timelineHandler(
  items: FeedDayItem[],
  total = countDays(items),
  onRequest?: (params: URLSearchParams) => void,
) {
  return http.get(`${base}/me/timeline`, ({ request }) => {
    const url = new URL(request.url);
    onRequest?.(url.searchParams);
    const limit = Number(url.searchParams.get("limit") ?? 10);
    const offset = Number(url.searchParams.get("offset") ?? 0);
    const days = [...new Set(items.map((item) => item.day))].slice(offset, offset + limit);
    const page = items.filter((item) => days.includes(item.day));
    return HttpResponse.json({ items: page, total, limit, offset } satisfies FeedDayResponse);
  });
}

/** An entitled account with nothing followed yet — the empty state, not an error. */
export function emptyTimelineHandler() {
  return timelineHandler([], 0);
}

function countDays(items: FeedDayItem[]): number {
  return new Set(items.map((item) => item.day)).size;
}
