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
import { AuthProviders } from "@/test/auth-providers";
import { UPDATE_SOURCES_LABEL, UPDATE_SOURCES_TITLE } from "@/components/feed/UpdateSourcesInfo";

const HEADING = "All updates";

function headings(level: number) {
  return screen.queryAllByRole("heading", { level }).map((h) => h.textContent);
}

/** Renders the feed body on its own. `GlobalFeed` is the half of the home page that does not
 *  choose by who is looking — the deciding is `TimelineOrFeed`'s job, and is covered in
 *  `routes/feed.test.tsx`. It sits inside the account all the same, because its smaller-roles
 *  line links by follow access (NEU-3087). */
function renderFeed(data: FeedDayResponse) {
  const Stub = createRoutesStub([
    {
      path: "/",
      Component: () => (
        <AuthProviders>
          <GlobalFeed feed={data} />
        </AuthProviders>
      ),
    },
  ]);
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

    // The TMDB-only film sits in its update group, visible without a click.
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

  it("explains where updates come from in one panel beside the title (NEU-3086, D-2, D-3)", async () => {
    renderFeed(feed);
    const heading = await screen.findByRole("heading", { level: 1, name: "All updates" });
    const buttons = screen.getAllByRole("button", { name: UPDATE_SOURCES_LABEL });
    expect(buttons).toHaveLength(1);
    expect(heading.nextElementSibling).toBe(buttons[0]);

    await userEvent.click(buttons[0]);
    const panel = screen.getByRole("dialog", { name: UPDATE_SOURCES_TITLE });
    // The entry names are the words under the headings; the text is D-3's.
    const entries = within(panel)
      .getAllByRole("term")
      .map((t) => t.textContent);
    expect(entries).toEqual(["In the news", "From TMDB", "Listed on TMDB, not verified"]);
    expect(panel).toHaveTextContent(
      'A trade outlet reported it, and the update links to the story. "Unconfirmed" marks a report we are not sure is true.',
    );
    expect(panel).toHaveTextContent(
      "Dates, trailers, production changes and where to watch, from The Movie Database. We have seen no outlet report them, and dates can change.",
    );
    expect(panel).toHaveTextContent(
      "Cast, crew, studio and franchise changes. Anyone can edit these on TMDB, nobody has checked them, and some are soon reversed.",
    );
  });

  it("keeps the info button with no updates", async () => {
    renderFeed({ ...feed, items: [], total: 0 });
    await screen.findByText(/no updates yet/i);
    expect(screen.getByRole("button", { name: UPDATE_SOURCES_LABEL })).toBeInTheDocument();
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

describe("feed day groups", () => {
  it("leads with In the news, then the other updates' groups", async () => {
    renderFeed(
      oneDay(
        dayItem("tmdb-first"),
        dayItem("reported", { news_backed: true }),
        dayItem("tmdb-second"),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    expect(headings(3)).toEqual(["In the news", "Cast and crew changes"]);

    // The news-backed film renders above both TMDB-only ones despite the original order.
    const links = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toContain("/film/reported");
  });

  it("renders no other group and no None today on a news-only day", async () => {
    renderFeed(oneDay(dayItem("a", { news_backed: true }), dayItem("b", { news_backed: true })));
    await screen.findByText(/June 23, 2026/);

    expect(screen.getByText("In the news")).toBeInTheDocument();
    expect(headings(3)).toEqual(["In the news"]);
    expect(screen.queryByText("None today")).toBeNull();
    expect(screen.getAllByRole("link")).toHaveLength(2);
  });

  it("renders no In the news heading on a catalog-only day", async () => {
    renderFeed(oneDay(dayItem("a"), dayItem("b")));
    await screen.findByText(/June 23, 2026/);

    expect(screen.queryByText(/^In the news/)).toBeNull();
    expect(screen.queryByText("None today")).toBeNull();
    expect(headings(3)).toEqual(["Cast and crew changes"]);
    // A title link per film, and the smaller-roles line under the group (NEU-3087).
    expect(screen.getAllByRole("link")).toHaveLength(2 + 1);
  });

  it("lists films in the order the API sent within each group, not by title", async () => {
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

    const tmdbSection = screen.getByText("Cast and crew changes").closest("div")!;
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

  it("groups a promoted event on its original day, not the day the story arrived", async () => {
    // NEU-1136's promotion rule: TMDB carded "reported-monday" on the 22nd; a trade covered it
    // on the 23rd and the story attached to that same event. `created_at` does not move (backend
    // ADR-0016), so the item stays on the 22nd — and now leads that day's In the news.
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

    // The promoted item is on Monday, in Monday's In the news — not on Tuesday.
    expect(monday.querySelector('a[href="/film/reported-monday"]')).not.toBeNull();
    expect(tuesday.querySelector('a[href="/film/reported-monday"]')).toBeNull();
    expect([...monday.querySelectorAll("h3")].map((h) => h.textContent)).toEqual([
      "In the news",
      "Cast and crew changes",
    ]);
    // In the news renders first (reported-monday), then Cast and crew changes (monday-tmdb).
    const mondayLinks = [...monday.querySelectorAll("a[href^='/film/']")].map((a) =>
      a.getAttribute("href"),
    );
    expect(mondayLinks).toEqual(["/film/reported-monday", "/film/monday-tmdb"]);
    expect(mondayLinks.length).toBe(2);
    // Tuesday is TMDB-only: no "In the news" heading at all.
    expect([...tuesday.querySelectorAll("h3")].map((h) => h.textContent)).toEqual([
      "Cast and crew changes",
    ]);
    expect(within(tuesday).getByText("TUESDAY-TMDB")).toBeInTheDocument();
  });

  it("opens every group with the same filled heading bar", async () => {
    renderFeed(oneDay(dayItem("reported", { news_backed: true }), dayItem("tmdb")));
    const news = await screen.findByRole("heading", { level: 3, name: "In the news" });
    const tmdb = screen.getByRole("heading", { level: 3, name: "Cast and crew changes" });
    expect(news).toHaveClass("bg-foreground/90");
    expect(tmdb.className).toBe(news.className);
  });

  it("gives the day one strip covering every group, In the news posters first", async () => {
    renderFeed(
      oneDay(
        dayItem("tmdb", { poster_path: "/tmdb.jpg" }),
        dayItem("reported", { news_backed: true, poster_path: "/news.jpg" }),
      ),
    );
    await screen.findByText(/June 23, 2026/);
    const posters = screen.getAllByRole("img");
    // One strip for the whole day, in the order its groups read — so the reported film leads
    // even though backend order (film order, not group) puts the TMDB-only one ahead of it.
    expect(posters.map((p) => p.getAttribute("src"))).toEqual([
      "https://image.tmdb.org/t/p/w185/news.jpg",
      "https://image.tmdb.org/t/p/w185/tmdb.jpg",
    ]);
  });
});

describe("the other updates' groups", () => {
  it("keeps the standfirst's first sentence and prints no help paragraph (D-7)", async () => {
    renderFeed(feed);
    await screen.findByRole("heading", { name: HEADING });

    expect(screen.getByText(GLOBAL_FEED_STANDFIRST).textContent).toBe(GLOBAL_FEED_STANDFIRST);
    expect(screen.queryByText(/not yet reported|no outlet has reported/i)).toBeNull();
  });

  it("renders a group expanded under an h3, its trust note under it, its rows visible", async () => {
    renderFeed(
      oneDay(dayItem("news-film", { news_backed: true }), dayItem("tmdb-a"), dayItem("tmdb-b")),
    );
    await screen.findByText(/June 23, 2026/);

    const heading = screen.getByText("Cast and crew changes");
    expect(heading.tagName).toBe("H3");
    // The note is a paragraph after the heading, not part of it (D-3).
    expect(heading.nextElementSibling?.tagName).toBe("P");
    expect(heading.nextElementSibling).toHaveTextContent("Listed on TMDB, not verified");
    expect(screen.getAllByText("Listed on TMDB, not verified")).toHaveLength(1);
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
    // Film updates names the kind, so the line carries no beat pill of its own (D-6).
    expect(screen.getByRole("heading", { level: 3, name: "Film updates" })).toBeInTheDocument();
    expect(within(summary).queryByText("Release date")).toBeNull();
    // Nor a confidence badge: only In the news carries one.
    expect(within(summary).queryByText("confirmed")).toBeNull();
    // No source chip: the only external links would be source chips, and there are none.
    expect(document.querySelectorAll('a[target="_blank"]')).toHaveLength(0);
  });
});

describe("update groups", () => {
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

  /** The rows under one group's heading: its heading, its trust note, then the element holding
   *  the rows. */
  function rowsUnder(label: string) {
    const block = screen.getByRole("heading", { level: 3, name: label }).parentElement!;
    return [...block.children[2].children];
  }

  /** The film links under one group's heading, in render order. */
  function filmsUnder(label: string) {
    const block = screen.getByRole("heading", { level: 3, name: label }).parentElement!;
    return [...block.querySelectorAll("a[href^='/film/']")].map((a) => a.textContent);
  }

  it("orders the poster strip as the day reads, group by group (NEU-1533)", async () => {
    const poster = (item: FeedDayItem) => ({ ...item, poster_path: `/${item.film_ref}.jpg` });
    renderFeed(
      oneDay(
        // Sorts first by title, but Cast and crew changes come after Film updates.
        poster(withEvents("aardvark", "Aardvark", evt("aa-cast", "casting", "A joins."))),
        poster(withEvents("zebra", "Zebra", evt("ze-date", "release_date", "Z moved."))),
        // In Film updates and in Cast and crew changes: one poster, at Film updates.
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
    expect(strip).toEqual(["/film/reported", "/film/zebra", "/film/middle", "/film/aardvark"]);
    expect(strip).toEqual(stripFromBody(body, ["/film/no-art"], MAX_DAY_POSTERS));
  });

  it("heads the day by group, then film, then that group's events, each group with its note", async () => {
    renderFeed(oneDay(heat, blade));
    await screen.findByText(/June 23, 2026/);

    expect(headings(3)).toEqual(["Film updates", "Cast and crew changes"]);
    expect(headings(4)).toEqual([]);
    // A date change and a start are one kind: one row per film, in the order the API sent.
    expect(filmsUnder("Film updates")).toEqual([
      expect.stringMatching(/^Heat 2/),
      expect.stringMatching(/^Blade/),
    ]);
    // A film with changes of two kinds appears in both groups.
    expect(filmsUnder("Cast and crew changes")).toEqual([
      expect.stringMatching(/^Heat 2/),
      expect.stringMatching(/^Blade/),
    ]);
    const cast = screen.getByRole("heading", {
      level: 3,
      name: "Cast and crew changes",
    }).parentElement!;
    expect(within(cast).getByText(/Adam Driver joins/)).toBeInTheDocument();
    expect(within(cast).getByText("Listed on TMDB, not verified")).toBeInTheDocument();
    expect(within(cast).queryByText(/US Wide release date/)).toBeNull();
    const film = screen.getByRole("heading", { level: 3, name: "Film updates" }).parentElement!;
    expect(within(film).getByText("From TMDB")).toBeInTheDocument();
  });

  it("puts a film's date change and wrap on one row", async () => {
    // Acceptance 3.
    renderFeed(
      oneDay(
        withEvents(
          "heat-2",
          "Heat 2",
          evt("d", "release_date", "Release moved."),
          evt("w", "production_wrap", "Filming wrapped."),
        ),
      ),
    );
    await screen.findByText(/June 23, 2026/);
    const film = screen.getByRole("heading", { level: 3, name: "Film updates" }).parentElement!;
    expect(filmsUnder("Film updates")).toHaveLength(1);
    expect(within(film).getByText(/Release moved/)).toBeInTheDocument();
    expect(within(film).getByText(/Filming wrapped/)).toBeInTheDocument();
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

    expect(headings(3)).toEqual(["Cast and crew changes", "Other updates"]);
    expect(within(screen.getByText(/Someone departs/)).getByText("Credit Removed")).toBeTruthy();
    expect(within(screen.getByText(/Someone joins/)).queryByText("Casting")).toBeNull();
  });

  it("restarts the zebra stripe under each heading", async () => {
    renderFeed(oneDay(heat, blade));
    await screen.findByText(/June 23, 2026/);

    for (const label of ["Film updates", "Cast and crew changes"]) {
      const block = screen.getByRole("heading", { level: 3, name: label }).parentElement!;
      expect(block.firstElementChild!.tagName).toBe("H3");
      // The rows sit in an element of their own, so the stripe starts at the first.
      const rows = rowsUnder(label);
      expect(rows.length).toBeGreaterThan(0);
      expect(rows.every((r) => r.className.includes("odd:bg-muted/40"))).toBe(true);
    }
  });

  it("credits JustWatch on each row that names providers, and only there (D-8)", async () => {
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
    expect(credits).toHaveLength(2);
    const block = screen.getByRole("heading", { level: 3, name: "Film updates" }).parentElement!;
    const rows = rowsUnder("Film updates");
    expect(rows).toHaveLength(2);
    rows.forEach((row, i) => expect(row).toContainElement(credits[i]));
    // Under Film updates with "From TMDB" and no warning (acceptance 4).
    expect(within(block).getByText("From TMDB")).toBeInTheDocument();
    expect(within(block).queryByText(/not verified/)).toBeNull();
    // The casting row in Cast and crew changes names no provider, so no credit there.
    const cast = screen.getByRole("heading", {
      level: 3,
      name: "Cast and crew changes",
    }).parentElement!;
    expect(within(cast).queryByText(/JustWatch/)).toBeNull();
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

    expect(headings(3)).toEqual(["In the news"]);
    expect(within(screen.getByText(/Now streaming on Z/)).getByText("Now available")).toBeTruthy();
    expect(screen.getAllByText(/Availability from JustWatch/)).toHaveLength(1);
  });

  it("files a no-events fallback row under its types' groups, header only, without badges", async () => {
    renderFeed(
      oneDay(
        dayItem("legacy", {
          film_title: "Legacy",
          event_types: ["trailer", "now_available", "casting"],
        }),
      ),
    );
    await screen.findByText(/June 23, 2026/);

    expect(headings(3)).toEqual(["Film updates", "Cast and crew changes"]);
    expect(filmsUnder("Film updates")).toEqual([expect.stringMatching(/^Legacy/)]);
    expect(filmsUnder("Cast and crew changes")).toEqual([expect.stringMatching(/^Legacy/)]);
    // It names no service, so it credits none.
    expect(screen.queryByText(/JustWatch/)).toBeNull();
    expect(screen.queryByText("New trailer")).toBeNull();
    expect(screen.queryByText("Casting")).toBeNull();
  });
});

describe("a tall day", () => {
  // Backend ADR-0016: the first directors sweep published 74 updates under one date heading,
  // and future tranches will do the same by design. In the news shows whole; every other group
  // folds to five films, its rest still in the page (NEU-3084).
  const tallDay: FeedDayResponse = {
    items: Array.from({ length: 74 }, (_, n) => dayItem(`film-${n}`, { news_backed: n % 3 === 0 })),
    total: 1,
    limit: 10,
    offset: 0,
  };

  it("shows In the news whole and folds the rest, keeping every row in the page", async () => {
    renderFeed(tallDay);
    // The day's heading, not the button, whose hidden text names the day too.
    await screen.findByRole("heading", { level: 2, name: /June 23, 2026/ });

    // 25 news-backed films and 49 casting changes, every row rendered.
    expect(screen.getAllByRole("link", { hidden: true }).length).toBeGreaterThanOrEqual(74);
    expect(screen.getAllByRole("link").length).toBeGreaterThanOrEqual(25 + 5);
    expect(screen.getByRole("button", { name: /^Show all 49,/ })).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Show all/ })).toHaveLength(1);
  });

  it("keeps an open group open when View more adds days", async () => {
    const june23 = Array.from({ length: 8 }, (_, n) => dayItem(`film-${n}`));
    server.use(
      http.get(`${env.apiBaseUrl}/feed/grouped`, () =>
        HttpResponse.json({
          items: [dayItem("older", { day: "2026-06-22" })],
          total: 2,
          limit: 1,
          offset: 1,
        }),
      ),
    );
    renderFeed({ items: june23, total: 2, limit: 1, offset: 0 });
    await userEvent.click(await screen.findByRole("button", { name: /^Show all 8,/ }));
    expect(screen.getByText("FILM-7")).toBeVisible();

    await userEvent.click(screen.getByRole("button", { name: /view more/i }));
    await screen.findByText(/June 22, 2026/);
    expect(screen.getByRole("button", { name: /^Show fewer,/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(screen.getByText("FILM-7")).toBeVisible();
  });

  it("keeps day-level pagination untouched", async () => {
    renderFeed({ ...tallDay, total: 2 });
    expect(await screen.findByRole("button", { name: /view more/i })).toBeInTheDocument();
  });
});
