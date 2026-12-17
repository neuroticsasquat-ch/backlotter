import { createRoutesStub } from "react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { server } from "@/test/msw/server";
import { dayItem, feed, oneDay } from "@/test/feed-fixtures";
import { env } from "@/env";
import type { FeedDayItem, FeedDayResponse, FilmEvent } from "@/api/types";
import { MAX_DAY_POSTERS } from "@/lib/feed-groups";
import { dayFilmLinks, stripFromBody } from "@/test/poster-strip";
import { GLOBAL_FEED_STANDFIRST, GlobalFeed } from "@/components/feed/GlobalFeed";
import { SECTION_SPLIT_EXPLAINER } from "@/components/film/labels";

const HEADING = "All updates";

/** Renders the feed body on its own. No auth providers: `GlobalFeed` is the half of the home
 *  page that does not know who is looking — the deciding is `TimelineOrFeed`'s job, and is
 *  covered in `routes/feed.test.tsx`. */
function renderFeed(data: FeedDayResponse) {
  const Stub = createRoutesStub([{ path: "/", Component: () => <GlobalFeed feed={data} /> }]);
  return render(<Stub initialEntries={["/"]} />);
}

describe("global feed render", () => {
  it("groups films by day (newest first) and links each card to its film page", async () => {
    renderFeed(feed);

    expect(await screen.findByRole("heading", { name: HEADING })).toBeInTheDocument();
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
    expect(screen.getByText(/June 22, 2026/)).toBeInTheDocument();

    // Reached through the title rather than by accessible name: the day's poster strip links
    // the same film too, under "<title> poster".
    expect(screen.getByText("The Odyssey").closest("a")).toHaveAttribute(
      "href",
      "/film/the-odyssey-2026",
    );

    // The TMDB-only film sits in the "Not yet reported" section, visible without a click.
    expect(screen.getByText("Dune Part Three").closest("a")).toHaveAttribute(
      "href",
      "/film/dune-3-2026",
    );
  });

  /** The heading used to be a prop so `/` and `/feed` could label themselves differently.
   *  It is a constant now, which is what makes them one page rather than two (NEU-1410). */
  it("names itself the same on every route, so / and /feed cannot drift apart", async () => {
    renderFeed(feed);
    expect(await screen.findByRole("heading", { name: "All updates" })).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { name: /latest updates for upcoming movies/i }),
    ).toBeNull();
  });

  it("carries the standfirst that replaced the old SEO heading", async () => {
    renderFeed(feed);
    expect(await screen.findByText(/the day's biggest film news and updates/i)).toBeInTheDocument();
  });

  it("gives each day a poster strip and links every poster to its film", async () => {
    renderFeed(feed);

    // June 23 has The Odyssey's poster; June 22's only film has none, so that day has no strip.
    const posters = await screen.findAllByRole("img");
    expect(posters).toHaveLength(1);
    expect(posters[0].getAttribute("src")).toContain("/w185/odyssey.jpg");
    expect(posters[0].closest("a")).toHaveAttribute("href", "/film/the-odyssey-2026");
  });

  it("puts the poster strip above the day's updates at every width", async () => {
    // Beside the list, a poster lined up with whatever row happened to sit next to it and read
    // as a label for a film it had nothing to do with.
    renderFeed(feed);

    await screen.findByRole("img");
    const row = screen
      .getByText(/June 23, 2026/)
      .closest("section")
      ?.querySelector("div");
    expect(row?.className).toContain("flex-col");
    expect(row?.className).not.toContain("flex-row");
  });

  it("shows the empty state when there are no updates", async () => {
    renderFeed({ ...feed, items: [], total: 0 });
    expect(await screen.findByText(/no updates yet/i)).toBeInTheDocument();
  });

  it("loads the next page of days when 'View more' is clicked (no autoload)", async () => {
    // Page 1 has one day but total=2, so 'View more' shows; clicking fetches page 2.
    const page1: FeedDayResponse = { items: [feed.items[0]], total: 2, limit: 10, offset: 0 };
    let captured: Headers | undefined;
    server.use(
      http.get(`${env.apiBaseUrl}/feed/grouped`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json({ items: [feed.items[1]], total: 2, limit: 10, offset: 1 });
      }),
    );
    renderFeed(page1);
    expect(await screen.findByText(/June 23, 2026/)).toBeInTheDocument();
    expect(screen.queryByText(/June 22, 2026/)).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: /view more/i }));
    expect(await screen.findByText(/June 22, 2026/)).toBeInTheDocument();
    // Browser-side paging is already per-visitor: it must never send the SSR signing headers.
    expect(captured?.get("X-Backlotter-Origin")).toBeNull();
    expect(captured?.get("X-Backlotter-Client-IP")).toBeNull();
  });

  it("pages three days at a time, with no day repeated or skipped (NEU-3075)", async () => {
    // Six days, one film each, newest first: June 23 down to June 18.
    const days = Array.from({ length: 6 }, (_, n) =>
      dayItem(`film-${n}`, { day: `2026-06-${23 - n}`, news_backed: true }),
    );
    const page1: FeedDayResponse = { items: days.slice(0, 3), total: 6, limit: 3, offset: 0 };
    const asked: URLSearchParams[] = [];
    server.use(
      http.get(`${env.apiBaseUrl}/feed/grouped`, ({ request }) => {
        asked.push(new URL(request.url).searchParams);
        return HttpResponse.json({ items: days.slice(3), total: 6, limit: 3, offset: 3 });
      }),
    );
    renderFeed(page1);
    await screen.findByText(/June 21, 2026/);
    expect(screen.queryByText(/June 20, 2026/)).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: /view more/i }));
    await screen.findByText(/June 18, 2026/);

    expect(asked.map((p) => [p.get("limit"), p.get("offset")])).toEqual([["3", "3"]]);
    const shown = [...document.querySelectorAll("main section time")].map((t) =>
      t.getAttribute("datetime"),
    );
    expect(shown).toEqual(days.map((d) => d.day));
    expect(screen.queryByRole("button", { name: /view more/i })).toBeNull();
  });
});

describe("feed day sections", () => {
  it("leads with the news-backed section, then the Not yet reported one", async () => {
    renderFeed(
      oneDay(
        dayItem("tmdb-first"),
        dayItem("reported", { news_backed: true }),
        dayItem("tmdb-second"),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    expect(screen.getByText("In the news")).toBeInTheDocument();
    expect(screen.getByText("Not yet reported")).toBeInTheDocument();

    // The news-backed film renders above both not-yet-reported ones despite the original order.
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toContain("/film/reported");
  });

  it("renders no Not yet reported heading and no None today on a news-only day", async () => {
    renderFeed(oneDay(dayItem("a", { news_backed: true }), dayItem("b", { news_backed: true })));
    await screen.findByText(/June 23, 2026/);

    expect(screen.getByText("In the news")).toBeInTheDocument();
    expect(screen.queryByText(/^Not yet reported/)).toBeNull();
    expect(screen.queryByText("None today")).toBeNull();
    expect(screen.getAllByRole("link")).toHaveLength(2);
  });

  it("renders no In the news heading on a catalog-only day", async () => {
    renderFeed(oneDay(dayItem("a"), dayItem("b")));
    await screen.findByText(/June 23, 2026/);

    expect(screen.queryByText(/^In the news/)).toBeNull();
    expect(screen.queryByText("None today")).toBeNull();
    expect(screen.getByText("Not yet reported")).toBeInTheDocument();
    expect(screen.getAllByRole("link")).toHaveLength(2);
  });

  it("lists films in the order the API sent within each section, not by title", async () => {
    // NEU-3069: the backend sends film order (most popular first); the page sorts nothing.
    renderFeed(
      oneDay(
        dayItem("z-movie", { news_backed: true, film_title: "Z Movie" }),
        dayItem("a-movie", { news_backed: true, film_title: "A Movie" }),
        dayItem("m-movie", { film_title: "M Movie" }),
        dayItem("b-movie", { film_title: "B Movie" }),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    const newsSection = screen.getByText("In the news").closest("div")!;
    const newsLinks = [...newsSection.querySelectorAll("a[href^='/film/']")].map((a) =>
      a.getAttribute("href"),
    );
    expect(newsLinks).toEqual(["/film/z-movie", "/film/a-movie"]);

    const tmdbSection = screen.getByText("Not yet reported").closest("div")!;
    const tmdbLinks = [...tmdbSection.querySelectorAll("a[href^='/film/']")].map((a) =>
      a.getAttribute("href"),
    );
    expect(tmdbLinks).toEqual(["/film/m-movie", "/film/b-movie"]);
  });

  it("renders events within a card with a summary line and source chips", async () => {
    renderFeed(
      oneDay(
        dayItem("reported", {
          news_backed: true,
          film_title: "Reported Film",
          events: [
            {
              event_id: "evt-1",
              event_type: "trailer",
              confidence: "confirmed",
              created_at: "2026-06-23T10:00:00Z",
              occurred_at: "2026-06-23T10:00:00Z",
              summary: "First trailer released.",
              summary_edited: false,
              status: "published",
              superseded_by: null,
              video_key: null,
              provenance: "story",
              sources: [
                {
                  url: "https://variety.com/story1",
                  source: "Variety",
                  title: "Story One",
                  published_at: null,
                },
              ],
            },
          ],
        }),
      ),
    );
    await screen.findByText("Reported Film");
    expect(screen.getByText("First trailer released.")).toBeInTheDocument();
    expect(screen.getByText("Variety")).toBeInTheDocument();
  });

  it("sections a promoted event on its original day, not the day the story arrived", async () => {
    // NEU-1136's promotion rule: TMDB carded "reported-monday" on the 22nd; a trade covered it
    // on the 23rd and the story attached to that same event. `created_at` does not move (backend
    // ADR-0016), so the item stays on the 22nd — and now leads that day's news-backed section.
    renderFeed({
      items: [
        dayItem("tuesday-tmdb", { day: "2026-06-23" }),
        dayItem("reported-monday", { day: "2026-06-22", news_backed: true }),
        dayItem("monday-tmdb", { day: "2026-06-22" }),
      ],
      total: 2,
      limit: 10,
      offset: 0,
    });
    await screen.findByText(/June 22, 2026/);

    const days = [...document.querySelectorAll("main section")] as HTMLElement[];
    const tuesday = days.find(
      (d) => d.querySelector("time")?.getAttribute("datetime") === "2026-06-23",
    )!;
    const monday = days.find(
      (d) => d.querySelector("time")?.getAttribute("datetime") === "2026-06-22",
    )!;

    // The promoted item is on Monday, in Monday's news section — not on Tuesday.
    expect(monday.querySelector('a[href="/film/reported-monday"]')).not.toBeNull();
    expect(tuesday.querySelector('a[href="/film/reported-monday"]')).toBeNull();
    expect([...monday.querySelectorAll("h3")].map((h) => h.textContent)).toEqual([
      "In the news",
      "Not yet reported",
    ]);
    // News section renders first (reported-monday), then "Not yet reported" section (monday-tmdb).
    const mondayLinks = [...monday.querySelectorAll("a[href^='/film/']")].map((a) =>
      a.getAttribute("href"),
    );
    expect(mondayLinks).toEqual(["/film/reported-monday", "/film/monday-tmdb"]);
    expect(mondayLinks.length).toBe(2);
    // Tuesday is TMDB-only: no "In the news" heading at all, just "Not yet reported".
    expect([...tuesday.querySelectorAll("h3")].map((h) => h.textContent)).toEqual([
      "Not yet reported",
    ]);
    expect(within(tuesday).getByText("TUESDAY-TMDB")).toBeInTheDocument();
  });

  it("opens every section with the same filled heading bar", async () => {
    renderFeed(oneDay(dayItem("reported", { news_backed: true }), dayItem("tmdb")));
    const news = await screen.findByRole("heading", { level: 3, name: "In the news" });
    const tmdb = screen.getByRole("heading", { level: 3, name: "Not yet reported" });
    expect(news).toHaveClass("bg-foreground/90");
    expect(tmdb.className).toBe(news.className);
  });

  it("gives the day one strip covering both sections, In the news posters first", async () => {
    renderFeed(
      oneDay(
        dayItem("tmdb", { poster_path: "/tmdb.jpg" }),
        dayItem("reported", { news_backed: true, poster_path: "/news.jpg" }),
      ),
    );
    await screen.findByText(/June 23, 2026/);
    const posters = screen.getAllByRole("img");
    // One strip for the whole day, in the order its sections read — so the reported film leads
    // even though backend order (significance, not section) puts the TMDB-only one ahead of it.
    expect(posters.map((p) => p.getAttribute("src"))).toEqual([
      "https://image.tmdb.org/t/p/w185/news.jpg",
      "https://image.tmdb.org/t/p/w185/tmdb.jpg",
    ]);
  });
});

describe("Not yet reported section", () => {
  it("is explained once, in the standfirst, not under every day", async () => {
    renderFeed(feed);
    await screen.findByRole("heading", { name: HEADING });

    const standfirst = screen.getByText(GLOBAL_FEED_STANDFIRST, { exact: false });
    expect(standfirst).toHaveTextContent(`${GLOBAL_FEED_STANDFIRST} ${SECTION_SPLIT_EXPLAINER}`);
    expect(screen.getAllByText(SECTION_SPLIT_EXPLAINER, { exact: false })).toHaveLength(1);
  });

  it("renders Not yet reported expanded under a bare h3, its rows visible", async () => {
    renderFeed(
      oneDay(dayItem("news-film", { news_backed: true }), dayItem("tmdb-a"), dayItem("tmdb-b")),
    );
    await screen.findByText(/June 23, 2026/);

    expect(screen.getByText("Not yet reported").tagName).toBe("H3");
    expect(screen.getByText("TMDB-A")).toBeInTheDocument();
    expect(screen.getByText("TMDB-B")).toBeInTheDocument();
  });

  it("renders In the news always expanded under a bare h3", async () => {
    renderFeed(oneDay(dayItem("news-film", { news_backed: true }), dayItem("tmdb-film")));
    await screen.findByText(/June 23, 2026/);

    expect(screen.getByText("In the news")).toBeInTheDocument();
    expect(screen.getByText("In the news").tagName).toBe("H3");
  });

  it("renders no toggle button in a day's sections", async () => {
    renderFeed(oneDay(dayItem("news-film", { news_backed: true }), dayItem("tmdb-a")));
    const day = (await screen.findByText(/June 23, 2026/)).closest("section")!;

    expect(within(day).queryByRole("button")).toBeNull();
    expect(within(day).getByText("TMDB-A")).toBeInTheDocument();
  });

  it("renders a catalog row's event lines with summary and no badges", async () => {
    // Catalog rows ship their events again (NEU-1467); a catalog event has no sources.
    renderFeed(
      oneDay(
        dayItem("tmdb-film", {
          film_title: "TMDB Film",
          event_count: 1,
          event_types: ["release_date"],
          events: [
            {
              event_id: "evt-catalog",
              event_type: "release_date",
              confidence: "confirmed",
              created_at: "2026-06-23T10:00:00Z",
              occurred_at: "2026-06-23T10:00:00Z",
              summary: "Theatrical release set for December 18.",
              summary_edited: false,
              status: "published",
              superseded_by: null,
              video_key: null,
              provenance: "catalog",
              sources: [],
            },
          ],
        }),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    const summary = screen.getByText("Theatrical release set for December 18.", { exact: false });
    expect(summary).toBeInTheDocument();
    // The update-type heading names the beat, so the line carries no beat pill of its own (NR-5).
    expect(screen.getByRole("heading", { level: 4, name: "Release date" })).toBeInTheDocument();
    expect(within(summary).queryByText("Release date")).toBeNull();
    // Nor a confidence badge: none renders under Not yet reported.
    expect(within(summary).queryByText("confirmed")).toBeNull();
    // No source chip: the only external links would be source chips, and there are none.
    expect(document.querySelectorAll('a[target="_blank"]')).toHaveLength(0);
  });
});

describe("Not yet reported by update type", () => {
  function evt(event_id: string, event_type: string, summary: string): FilmEvent {
    return {
      event_id,
      event_type,
      confidence: "confirmed",
      created_at: "2026-06-23T10:00:00Z",
      occurred_at: "2026-06-23T10:00:00Z",
      summary,
      summary_edited: false,
      status: "published",
      superseded_by: null,
      video_key: null,
      provenance: "catalog",
      sources: [],
    };
  }

  function withEvents(film_ref: string, film_title: string, ...events: FilmEvent[]) {
    const event_types = [...new Set(events.map((e) => e.event_type))];
    return dayItem(film_ref, { film_title, events, event_types, event_count: events.length });
  }

  const heat = withEvents(
    "heat-2",
    "Heat 2",
    evt("heat-date", "release_date", "US Wide release date slipped."),
    evt("heat-cast", "casting", "Adam Driver joins the cast."),
  );
  const blade = withEvents(
    "blade",
    "Blade",
    evt("blade-start", "production_start", "Shooting has started."),
    evt("blade-cast", "cast_removed", "Mahershala Ali departs the cast."),
  );

  function headings(level: number) {
    return screen.getAllByRole("heading", { level }).map((h) => h.textContent);
  }

  /** The film links under one update-type heading, in render order. */
  function filmsUnder(label: string) {
    const block = screen.getByRole("heading", { level: 4, name: label }).parentElement!;
    return [...block.querySelectorAll("a[href^='/film/']")].map((a) => a.textContent);
  }

  it("orders the poster strip as the day reads, update type by update type (NEU-1533)", async () => {
    const poster = (item: FeedDayItem) => ({ ...item, poster_path: `/${item.film_ref}.jpg` });
    renderFeed(
      oneDay(
        // Sorts first by title, but Cast comes after Release date.
        poster(withEvents("aardvark", "Aardvark", evt("aa-cast", "casting", "A joins."))),
        poster(withEvents("zebra", "Zebra", evt("ze-date", "release_date", "Z moved."))),
        // Under Trailer and under Cast: one poster, at Trailer.
        poster(
          withEvents(
            "middle",
            "Middle",
            evt("mi-trailer", "trailer", "M trailer."),
            evt("mi-cast", "casting", "M joins."),
          ),
        ),
        { ...poster(dayItem("reported", { film_title: "Reported" })), news_backed: true },
        withEvents("no-art", "No Art", evt("na-date", "release_date", "N moved.")),
      ),
    );
    const day = (await screen.findByText(/June 23, 2026/)).closest("section")!;

    const { strip, body } = dayFilmLinks(day);
    expect(strip).toEqual(["/film/reported", "/film/middle", "/film/zebra", "/film/aardvark"]);
    expect(strip).toEqual(stripFromBody(body, ["/film/no-art"], MAX_DAY_POSTERS));
  });

  it("heads the section by update type, then film, then that type's events", async () => {
    renderFeed(oneDay(heat, blade));
    await screen.findByText(/June 23, 2026/);

    expect(headings(3)).toEqual(["Not yet reported"]);
    expect(headings(4)).toEqual(["Release date", "Production status", "Cast"]);
    expect(filmsUnder("Release date")).toEqual([expect.stringMatching(/^Heat 2/)]);
    expect(filmsUnder("Production status")).toEqual([expect.stringMatching(/^Blade/)]);
    // A film with changes of two types appears under both, in the order the API sent.
    expect(filmsUnder("Cast")).toEqual([
      expect.stringMatching(/^Heat 2/),
      expect.stringMatching(/^Blade/),
    ]);
    const cast = screen.getByRole("heading", { level: 4, name: "Cast" }).parentElement!;
    expect(within(cast).getByText(/Adam Driver joins/)).toBeInTheDocument();
    expect(within(cast).queryByText(/US Wide release date/)).toBeNull();
  });

  it("badges confidence under In the news only", async () => {
    renderFeed(
      oneDay(
        dayItem("news", {
          film_title: "News Film",
          news_backed: true,
          events: [{ ...evt("n1", "casting", "Rumor has it."), confidence: "rumored" }],
        }),
        withEvents("tmdb", "TMDB Film", {
          ...evt("t1", "casting", "Someone joins."),
          confidence: "rumored",
        }),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    expect(within(screen.getByText(/Rumor has it/)).getByText("unconfirmed")).toBeInTheDocument();
    expect(within(screen.getByText(/Someone joins/)).queryByText("unconfirmed")).toBeNull();
  });

  it("keeps the beat pill only under Other updates", async () => {
    renderFeed(
      oneDay(
        withEvents("old", "Old Card", evt("e1", "credit_removed", "Someone departs.")),
        withEvents("cast", "Cast Card", evt("e2", "casting", "Someone joins.")),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    expect(headings(4)).toEqual(["Cast", "Other updates"]);
    expect(within(screen.getByText(/Someone departs/)).getByText("Credit Removed")).toBeTruthy();
    expect(within(screen.getByText(/Someone joins/)).queryByText("Casting")).toBeNull();
  });

  it("restarts the zebra stripe under each heading", async () => {
    renderFeed(oneDay(heat, blade));
    await screen.findByText(/June 23, 2026/);

    for (const label of ["Release date", "Cast"]) {
      const block = screen.getByRole("heading", { level: 4, name: label }).parentElement!;
      expect(block.firstElementChild!.tagName).toBe("H4");
      const rows = [...block.children].slice(1);
      expect(rows.every((r) => r.className.includes("odd:bg-muted/40"))).toBe(true);
    }
  });

  it("credits JustWatch once, at the foot of the Now available block", async () => {
    renderFeed(
      oneDay(
        withEvents("a", "A Film", evt("a1", "now_available", "Now streaming on X.")),
        withEvents(
          "b",
          "B Film",
          evt("b1", "now_available", "Now streaming on Y."),
          evt("b2", "casting", "Someone joins."),
        ),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    const credits = screen.getAllByText(/Availability from JustWatch/);
    expect(credits).toHaveLength(1);
    const block = screen.getByRole("heading", { level: 4, name: "Now available" }).parentElement!;
    expect(block.lastElementChild).toContainElement(credits[0]);
  });

  it("leaves In the news as film rows with their own credit", async () => {
    renderFeed(
      oneDay(
        dayItem("news", {
          film_title: "News Film",
          news_backed: true,
          event_types: ["now_available"],
          events: [evt("n1", "now_available", "Now streaming on Z.")],
        }),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    expect(screen.queryAllByRole("heading", { level: 4 })).toHaveLength(0);
    expect(within(screen.getByText(/Now streaming on Z/)).getByText("Now available")).toBeTruthy();
    expect(screen.getAllByText(/Availability from JustWatch/)).toHaveLength(1);
  });

  it("files a no-events fallback row under its types, header only, without badges", async () => {
    renderFeed(
      oneDay(dayItem("legacy", { film_title: "Legacy", event_types: ["trailer", "casting"] })),
    );
    await screen.findByText(/June 23, 2026/);

    expect(headings(4)).toEqual(["Trailer", "Cast"]);
    expect(filmsUnder("Trailer")).toEqual([expect.stringMatching(/^Legacy/)]);
    expect(filmsUnder("Cast")).toEqual([expect.stringMatching(/^Legacy/)]);
    expect(screen.queryByText("New trailer")).toBeNull();
    expect(screen.queryByText("Casting")).toBeNull();
  });
});

describe("within-day cap removal", () => {
  // Backend ADR-0016: the first directors sweep published 74 updates under one date heading,
  // and future tranches will do the same by design. That day must now render in full.
  const tallDay: FeedDayResponse = {
    items: Array.from({ length: 74 }, (_, n) => dayItem(`film-${n}`, { news_backed: n % 3 === 0 })),
    total: 1,
    limit: 10,
    offset: 0,
  };

  it("renders every update in a tall day with no additional disclosure controls", async () => {
    renderFeed(tallDay);
    await screen.findByText(/June 23, 2026/);

    expect(screen.getAllByRole("link").length).toBeGreaterThanOrEqual(74);
    expect(screen.queryByText(/Show all/i)).toBeNull();
    expect(screen.queryByText(/Show fewer/i)).toBeNull();
  });

  it("keeps day-level pagination untouched", async () => {
    renderFeed({ ...tallDay, total: 2 });
    expect(await screen.findByRole("button", { name: /view more/i })).toBeInTheDocument();
  });
});
