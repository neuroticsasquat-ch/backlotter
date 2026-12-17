import { describe, expect, it } from "vitest";
import { makeEvent } from "@/test/msw/entity-events";
import { isNewsBacked, layoutEntityActivity } from "@/lib/entity-activity";

/** A card with a summary to tell it by. `at` is its `created_at`, the axis the list is ordered
 *  and paged on. */
function card(summary: string, at: string, overrides: Parameters<typeof makeEvent>[0] = {}) {
  return makeEvent({ event_id: `id-${summary}`, summary, created_at: at, ...overrides });
}

const summaries = (events: { summary: string }[]) => events.map((e) => e.summary);

type Day = ReturnType<typeof layoutEntityActivity>[number];

/** The day's In the news cards, or none. */
const news = (day: Day) => day.groups.find((g) => g.key === "news")?.events ?? [];

/** The day's other groups, the ones a story has not reached. */
const unreported = (day: Day) => day.groups.filter((g) => g.key !== "news");

describe("isNewsBacked", () => {
  it("reads the story flag, whatever the card's provenance", () => {
    // A TMDB-carded beat a trade covered afterwards keeps `provenance: "catalog"` for ever,
    // and a story-born card can lose its only story (CONTEXT.md **News-backed**).
    expect(isNewsBacked(makeEvent({ provenance: "catalog", news_backed: true }))).toBe(true);
    expect(isNewsBacked(makeEvent({ provenance: "story", news_backed: false }))).toBe(false);
  });

  it("falls back to provenance for a card with no flag", () => {
    // An API older than NEU-3051, for the minutes between the two deploys.
    expect(isNewsBacked(makeEvent({ provenance: "story", news_backed: undefined }))).toBe(true);
    expect(isNewsBacked(makeEvent({ provenance: "catalog", news_backed: undefined }))).toBe(false);
  });
});

describe("layoutEntityActivity", () => {
  it("lays out nothing for no cards", () => {
    expect(layoutEntityActivity([])).toEqual([]);
  });

  it("groups cards by the UTC day they were published, newest day first", () => {
    const days = layoutEntityActivity([
      card("late", "2026-09-20T23:59:00Z"),
      card("early", "2026-09-20T00:01:00Z"),
      card("day before", "2026-09-19T23:59:00Z"),
    ]);

    expect(days.map((d) => d.dayKey)).toEqual(["2026-09-20", "2026-09-19"]);
    expect(days[0].heading).toBe("Sunday, September 20, 2026");
    expect(summaries(news(days[0]))).toEqual(["late", "early"]);
    expect(summaries(news(days[1]))).toEqual(["day before"]);
  });

  it("files a covered card under In the news by the story flag, whatever its type", () => {
    const [day] = layoutEntityActivity([
      card("covered", "2026-09-20T12:00:00Z", { news_backed: true }),
      card("uncovered", "2026-09-20T11:00:00Z", { news_backed: false }),
    ]);

    expect(summaries(news(day))).toEqual(["covered"]);
    expect(unreported(day)).toHaveLength(1);
    expect(summaries(unreported(day)[0].events)).toEqual(["uncovered"]);
  });

  it("puts each uncovered card in its type's update group, groups in their fixed order", () => {
    // D-1 and D-5: a role is a cast and crew change, a cancellation a film update, a company a
    // studio and franchise change, an unknown type Other updates. Handed over newest first with
    // the groups out of order, as a real day arrives.
    const uncovered = (summary: string, at: string, event_type: string) =>
      card(summary, at, { event_type, news_backed: false });
    const [day] = layoutEntityActivity([
      uncovered("mystery", "2026-09-20T16:00:00Z", "first_look"),
      uncovered("studio", "2026-09-20T15:00:00Z", "company_attached"),
      uncovered("canceled", "2026-09-20T14:00:00Z", "canceled"),
      uncovered("crew removed", "2026-09-20T13:00:00Z", "crew_removed"),
      uncovered("crew attached", "2026-09-20T12:00:00Z", "crew_attached"),
      uncovered("casting", "2026-09-20T11:00:00Z", "casting"),
    ]);

    expect(news(day)).toEqual([]);
    expect(day.groups.map((g) => [g.key, g.label, g.note, summaries(g.events)])).toEqual([
      ["film", "Film updates", "From TMDB", ["canceled"]],
      [
        "cast_crew",
        "Cast and crew changes",
        "Listed on TMDB, not verified",
        ["crew removed", "crew attached", "casting"],
      ],
      [
        "studio_franchise",
        "Studio and franchise changes",
        "Listed on TMDB, not verified",
        ["studio"],
      ],
      ["other", "Other updates", "Listed on TMDB, not verified", ["mystery"]],
    ]);
  });

  it("leaves out a group with nothing in it", () => {
    const [newsOnly, catalogOnly] = layoutEntityActivity([
      card("covered", "2026-09-20T12:00:00Z", { news_backed: true }),
      card("uncovered", "2026-09-19T12:00:00Z", { news_backed: false, event_type: "canceled" }),
    ]);

    expect(newsOnly.groups.map((g) => g.key)).toEqual(["news"]);
    expect(catalogOnly.groups.map((g) => g.key)).toEqual(["film"]);
  });

  it("keeps a day that straddles two pages as one day", () => {
    // Load more appends the next page to the list, and the day at the boundary is usually on
    // both sides of it. Laid out over the whole list, it is one group.
    const pageOne = [
      card("a", "2026-09-20T12:00:00Z"),
      card("b", "2026-09-19T18:00:00Z", { news_backed: false }),
    ];
    const pageTwo = [
      card("c", "2026-09-19T09:00:00Z"),
      card("d", "2026-09-19T08:00:00Z", { news_backed: false }),
      card("e", "2026-09-18T12:00:00Z"),
    ];

    const days = layoutEntityActivity([...pageOne, ...pageTwo]);

    expect(days.map((d) => d.dayKey)).toEqual(["2026-09-20", "2026-09-19", "2026-09-18"]);
    expect(summaries(news(days[1]))).toEqual(["c"]);
    expect(summaries(unreported(days[1])[0].events)).toEqual(["b", "d"]);
  });
});
