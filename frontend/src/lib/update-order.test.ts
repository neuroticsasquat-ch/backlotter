import { describe, expect, it } from "vitest";
import type { FilmDayGroup, FilmEvent } from "@/api/types";
import { makeEvent } from "@/test/msw/entity-events";
import { entityUpdatesInOrder, filmUpdatesInOrder, instantKey } from "@/lib/update-order";

/** A film-page event told by its id, that happened at `occurred` and was carded at `created`. */
function filmEvent(event_id: string, occurred: string, created = occurred): FilmEvent {
  return {
    event_id,
    event_type: "casting",
    confidence: "confirmed",
    created_at: created,
    occurred_at: occurred,
    summary: event_id,
    summary_edited: false,
    status: "published",
    superseded_by: null,
    video_key: null,
    provenance: "story",
    sources: [],
  };
}

function day(news: FilmEvent[], tmdb: FilmEvent[] = []): FilmDayGroup {
  return { day: "x", heading: "x", news_events: news, tmdb_events: tmdb };
}

const ids = (rows: { event: { event_id: string } }[]) => rows.map((r) => r.event.event_id);

describe("instantKey", () => {
  it("orders a time with no fraction before one a microsecond later", () => {
    // Pydantic drops a zero fraction, so string comparison would put the later one first.
    expect(instantKey("2026-06-01T00:00:00.000001Z")).toBeGreaterThan(
      instantKey("2026-06-01T00:00:00Z"),
    );
  });
});

describe("filmUpdatesInOrder", () => {
  it("joins every day's two lists into one, newest occurred_at first", () => {
    const rows = filmUpdatesInOrder([
      day(
        [
          filmEvent("news-early", "2026-06-03T08:00:00Z"),
          filmEvent("news-late", "2026-06-03T20:00:00Z"),
        ],
        [filmEvent("tmdb-mid", "2026-06-03T12:00:00Z")],
      ),
      day([], [filmEvent("older-day", "2026-06-01T12:00:00Z")]),
    ]);
    expect(ids(rows)).toEqual(["news-late", "tmdb-mid", "news-early", "older-day"]);
  });

  it("marks which list each came from", () => {
    const rows = filmUpdatesInOrder([
      day([filmEvent("news", "2026-06-02T00:00:00Z")], [filmEvent("tmdb", "2026-06-01T00:00:00Z")]),
    ]);
    expect(rows.map((r) => r.newsBacked)).toEqual([true, false]);
  });

  it("orders two times that differ only below a millisecond", () => {
    const rows = filmUpdatesInOrder([
      day(
        [],
        [
          filmEvent("whole-second", "2026-06-01T00:00:00Z"),
          filmEvent("a-microsecond-on", "2026-06-01T00:00:00.000001Z"),
        ],
      ),
    ]);
    expect(ids(rows)).toEqual(["a-microsecond-on", "whole-second"]);
  });

  it("breaks a tie on created_at, newest first, then keeps the page's old order", () => {
    const t = "2026-06-01T00:00:00Z";
    const rows = filmUpdatesInOrder([
      day(
        [
          filmEvent("news-a", t, "2026-06-05T00:00:00Z"),
          filmEvent("news-b", t, "2026-06-05T00:00:00Z"),
        ],
        [
          filmEvent("tmdb-later", t, "2026-06-06T00:00:00Z"),
          filmEvent("tmdb", t, "2026-06-05T00:00:00Z"),
        ],
      ),
    ]);
    // `tmdb-later` was published last. The other three tie on both times and keep the order
    // the page read them in: news first, each list newest first (the API sends oldest first).
    expect(ids(rows)).toEqual(["tmdb-later", "news-b", "news-a", "tmdb"]);
  });

  it("returns nothing for no days", () => {
    expect(filmUpdatesInOrder([])).toEqual([]);
  });
});

describe("entityUpdatesInOrder", () => {
  const card = (event_id: string, occurred_at: string, news_backed = true) =>
    makeEvent({ event_id, occurred_at, news_backed });

  it("sorts every loaded update by occurred_at, newest first, keeping the API's order on ties", () => {
    const rows = entityUpdatesInOrder([
      card("published-last", "2026-09-18T00:00:00Z"),
      card("tie-first", "2026-09-20T00:00:00Z"),
      card("tie-second", "2026-09-20T00:00:00Z"),
      card("sub-ms", "2026-09-18T00:00:00.000001Z", false),
    ]);
    expect(ids(rows)).toEqual(["tie-first", "tie-second", "sub-ms", "published-last"]);
    expect(rows.map((r) => r.newsBacked)).toEqual([true, true, false, true]);
  });

  it("does not reorder its input", () => {
    const items = [card("older", "2026-09-01T00:00:00Z"), card("newer", "2026-09-02T00:00:00Z")];
    entityUpdatesInOrder(items);
    expect(items.map((e) => e.event_id)).toEqual(["older", "newer"]);
  });
});
