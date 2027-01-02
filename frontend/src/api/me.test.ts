import { describe, expect, it, vi } from "vitest";
import { createElement, type ReactNode } from "react";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { server } from "@/test/msw/server";
import { followGraphHandlers } from "@/test/msw/follows";
import { env } from "@/env";
import { ApiError } from "./client";
import { followsKey, myFilmsCalendarPageKey, timelineKey } from "./query-keys";
import {
  createFollow,
  deleteFollow,
  fetchFollows,
  fetchMyFilmsCalendar,
  fetchTimeline,
  isEntitlementError,
  isFollowLimitError,
  makeFollowLive,
  useToggleFollow,
} from "./me";

const base = env.apiBaseUrl;

const PERSON = { entityType: "person" as const, entityId: "505710", label: "Zendaya" };
const FILM_ID = "11111111-1111-4111-8111-111111111111";
const TITLE = { entityType: "title", entityId: FILM_ID, label: "The Odyssey" } as const;

describe("isEntitlementError", () => {
  it("recognises the 403 the gate answers with", () => {
    expect(
      isEntitlementError(new ApiError(403, "forbidden", { detail: "entitlement_required" })),
    ).toBe(true);
  });

  it("leaves every other failure alone", () => {
    // A 403 for another reason, a different status, and a non-ApiError all stay errors: the
    // locked state is a specific thing to render, not a catch-all for "the write failed".
    expect(isEntitlementError(new ApiError(403, "forbidden", { detail: "csrf_invalid" }))).toBe(
      false,
    );
    expect(isEntitlementError(new ApiError(404, "not found", { detail: "follow_not_found" }))).toBe(
      false,
    );
    expect(isEntitlementError(new Error("network"))).toBe(false);
  });
});

describe("isFollowLimitError", () => {
  it("recognises the refusal of a new follow at the limit, and no other 403", () => {
    const refusal = (detail: string) => new ApiError(403, "forbidden", { detail });
    expect(isFollowLimitError(refusal("follow_limit_reached"))).toBe(true);
    expect(isFollowLimitError(refusal("verification_required"))).toBe(false);
  });
});

describe("follow fetchers", () => {
  it("round-trips a follow through create, list and delete", async () => {
    const graph = followGraphHandlers();
    server.use(...graph.handlers);

    await createFollow(PERSON);
    expect((await fetchFollows()).items).toEqual([
      expect.objectContaining({ entity_type: "person", entity_id: "505710", source: "manual" }),
    ]);

    await deleteFollow(PERSON);
    expect((await fetchFollows()).items).toEqual([]);
  });

  it("posts the entity as the backend spells it", async () => {
    let body: unknown;
    server.use(
      http.post(`${base}/me/follows`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json({}, { status: 201 });
      }),
    );

    await createFollow(PERSON);

    expect(body).toEqual({ entity_type: "person", entity_id: "505710" });
  });

  it("addresses the unfollow by type and id", async () => {
    let path = "";
    server.use(
      http.delete(`${base}/me/follows/:entityType/:entityId`, ({ request }) => {
        path = new URL(request.url).pathname;
        return new HttpResponse(null, { status: 204 });
      }),
    );

    await deleteFollow({ entityType: "title", entityId: FILM_ID, label: "The Odyssey" });

    expect(path).toBe(`/me/follows/title/${FILM_ID}`);
  });

  it("makes a follow live by type and id", async () => {
    let path = "";
    server.use(
      http.put(`${base}/me/follows/:entityType/:entityId/live`, ({ request }) => {
        path = new URL(request.url).pathname;
        return HttpResponse.json({});
      }),
    );

    await makeFollowLive({ entity_type: "title", entity_id: FILM_ID });

    expect(path).toBe(`/me/follows/title/${FILM_ID}/live`);
  });
});

describe("timeline fetcher", () => {
  it("pages through query parameters the backend's grouped contract understands", async () => {
    let url: URL | undefined;
    server.use(
      http.get(`${base}/me/timeline`, ({ request }) => {
        url = new URL(request.url);
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 20 });
      }),
    );

    await fetchTimeline({ limit: 10, offset: 20 });

    expect(url?.pathname).toBe("/me/timeline");
    expect(url?.searchParams.get("limit")).toBe("10");
    expect(url?.searchParams.get("offset")).toBe("20");
  });

  it("returns the grouped feed shape unchanged, so the feed components can render it", async () => {
    // NEU-1351's contract: `/me/timeline` answers exactly as `/feed/grouped` does. Anything
    // that had to be translated here would mean the two surfaces had drifted.
    server.use(
      http.get(`${base}/me/timeline`, () =>
        HttpResponse.json({
          items: [{ film_ref: "a-film", day: "2026-06-23" }],
          total: 1,
          limit: 10,
          offset: 0,
        }),
      ),
    );

    const page = await fetchTimeline({ limit: 10, offset: 0 });

    expect(page).toMatchObject({ total: 1, limit: 10, offset: 0 });
    expect(page.items[0]).toMatchObject({ film_ref: "a-film", day: "2026-06-23" });
  });
});

describe("My films calendar", () => {
  it("asks for one page of the reader's own calendar of one kind, by date", async () => {
    let url: URL | undefined;
    server.use(
      http.get(`${base}/me/calendar`, ({ request }) => {
        url = new URL(request.url);
        return HttpResponse.json({ items: [], total: 0, limit: 20, offset: 1 });
      }),
    );

    await fetchMyFilmsCalendar({ kind: "home", limit: 20, offset: 1 });

    expect(url?.pathname).toBe("/me/calendar");
    expect(url?.searchParams.get("kind")).toBe("home");
    expect(url?.searchParams.get("limit")).toBe("20");
    expect(url?.searchParams.get("offset")).toBe("1");
  });

  it("returns the public calendar's shape unchanged, so one component renders both tabs", async () => {
    // NEU-1411's contract: `/me/calendar` answers exactly as `/calendar` does. Anything that
    // had to be translated here would mean the two tabs had drifted.
    server.use(
      http.get(`${base}/me/calendar`, () =>
        HttpResponse.json({
          items: [{ film_ref: "a-film", release_date: "2026-07-04", release_type: "wide" }],
          total: 1,
          limit: 20,
          offset: 0,
        }),
      ),
    );

    const page = await fetchMyFilmsCalendar({ kind: "theatrical", limit: 20, offset: 0 });

    expect(page).toMatchObject({ total: 1, limit: 20, offset: 0 });
    expect(page.items[0]).toMatchObject({ film_ref: "a-film", release_date: "2026-07-04" });
  });

  it("caches every page under the follows, so a follow change refreshes it", () => {
    // `useToggleFollow` invalidates `followsKey`, which is a prefix match — the calendar
    // refetches with no extra wiring, and a re-read of `/me` drops it with the list it is a
    // view of (D-1412.3). That prefix moved from the watchlist to the follows when EF-14
    // retired the watchlist, and the calendar is a view of the title follows now.
    for (const kind of ["theatrical", "home"] as const) {
      expect(myFilmsCalendarPageKey(kind, 20, 0).slice(0, followsKey.length)).toEqual([
        ...followsKey,
      ]);
    }
  });

  it("keys each calendar kind's pages apart", () => {
    // Both kinds are mounted at once once the reader has opened both (D-1542.3); one key for
    // both would hand the At home panel the In theaters page.
    expect(myFilmsCalendarPageKey("theatrical", 20, 0)).not.toEqual(
      myFilmsCalendarPageKey("home", 20, 0),
    );
  });
});

describe("useToggleFollow — what a follow refreshes", () => {
  /** A client whose `invalidateQueries` we can read back, wrapped for `renderHook`. */
  function harness() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client: qc }, children);
    return { qc, invalidate, wrapper };
  }

  /** The query keys a run invalidated, stringified so `toContain` can compare them by value.
   *  `unknown[]` rather than the spy's own call type: `invalidateQueries` is overloaded, and
   *  the inferred tuple loses the filter argument we are actually reading. */
  const invalidatedKeys = (spy: { mock: { calls: unknown[][] } }) =>
    spy.mock.calls.map((call) => JSON.stringify((call[0] as { queryKey?: unknown }).queryKey));

  it("invalidates the timeline as well as the follows", async () => {
    // A follow is what `/` is built from, so the home page has to be re-read. The follows list
    // alone would leave a just-followed film missing from the timeline until something else
    // refetched it — and `followsKey` is what carries the My films calendar along with it,
    // since that key sits under this one (EF-14).
    server.use(...followGraphHandlers().handlers);
    const { invalidate, wrapper } = harness();
    const { result } = renderHook(() => useToggleFollow(), { wrapper });

    result.current.mutate({ target: TITLE, following: false });

    await waitFor(() => expect(result.current.isSuccess).toBe(true));
    expect(invalidatedKeys(invalidate)).toContain(JSON.stringify(timelineKey));
    expect(invalidatedKeys(invalidate)).toContain(JSON.stringify(followsKey));
  });

  it("leaves the timeline alone when the request failed", async () => {
    // Invalidation is on success only: a rolled-back toggle leaves the follow graph the
    // timeline was already built from, so re-reading it would fetch the same days.
    server.use(
      http.post(`${base}/me/follows`, () => HttpResponse.json({ detail: "boom" }, { status: 500 })),
    );
    const { invalidate, wrapper } = harness();
    const { result } = renderHook(() => useToggleFollow(), { wrapper });

    result.current.mutate({ target: TITLE, following: false });

    await waitFor(() => expect(result.current.isError).toBe(true));
    expect(invalidatedKeys(invalidate)).not.toContain(JSON.stringify(timelineKey));
  });
});
