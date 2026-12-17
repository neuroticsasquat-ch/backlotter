import { createRoutesStub } from "react-router";
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { dayItem } from "@/test/feed-fixtures";
import type { FeedDayItem, FeedVia, FilmEvent } from "@/api/types";
import { SMALLER_ROLES_LINK } from "@/components/feed/SmallerRolesLine";
import { TimelineDayGroups } from "@/components/feed/TimelineDayGroups";
import { MAX_DAY_POSTERS } from "@/lib/feed-groups";
import { dayFilmLinks, stripFromBody } from "@/test/poster-strip";

/** Renders the timeline's day body on its own, inside a router for its links. The page around
 *  it — empty state, lapsed panel, paging — is `TimelinePage`'s and is covered through the home
 *  route in `routes/feed.test.tsx`. */
function renderDays(items: FeedDayItem[]) {
  const Stub = createRoutesStub([
    { path: "/", Component: () => <TimelineDayGroups items={items} /> },
  ]);
  return render(<Stub initialEntries={["/"]} />);
}

function evt(
  event_id: string,
  event_type: string,
  summary: string,
  overrides: Partial<FilmEvent> = {},
): FilmEvent {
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
    ...overrides,
  };
}

/** One timeline row: a film, reached by `via` (omitted for a title row), carrying `events`. */
function row(
  film_ref: string,
  film_title: string,
  via: FeedVia | null | undefined,
  events: FilmEvent[],
  overrides: Partial<FeedDayItem> = {},
): FeedDayItem {
  const event_types = [...new Set(events.map((e) => e.event_type))];
  return dayItem(film_ref, {
    film_title,
    events,
    event_types,
    top_event_type: event_types[0],
    event_count: events.length,
    ...(via === undefined ? {} : { via }),
    ...overrides,
  });
}

const villeneuve: FeedVia = {
  entity_type: "person",
  entity_id: "137427",
  name: "Denis Villeneuve",
  ref: "137427-denis-villeneuve",
};
const legendary: FeedVia = {
  entity_type: "company",
  entity_id: "923",
  name: "Legendary Pictures",
  ref: "923-legendary-pictures",
};
const duneSaga: FeedVia = {
  entity_type: "franchise",
  entity_id: "726871",
  name: "Dune Collection",
  ref: "726871-dune-collection",
};

const cancel = evt("dune-cancel", "canceled", "The film has been canceled.");

/** The block headings (h3) in render order. */
function blockHeadings() {
  return screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
}

/** The block an h3 heads: its heading's parent. */
function block(label: string) {
  return screen.getByRole("heading", { level: 3, name: label }).parentElement!;
}

describe("timeline day by follow block", () => {
  it("renders all four blocks in order, with the heading ladder h2 → h3 → h4", () => {
    renderDays([
      row("heat-2", "Heat 2", null, [evt("heat-date", "release_date", "Date slipped.")]),
      row("dune-3", "Dune Part Three", villeneuve, [
        evt("dune-casting", "casting", "Villeneuve attached as director."),
      ]),
      row("dune-3", "Dune Part Three", legendary, [
        evt("dune-co", "company_attached", "Legendary Pictures joins as a production company."),
      ]),
      row("dune-3", "Dune Part Three", duneSaga, [
        evt("dune-coll", "collection_attached", "Dune Part Three joins the Dune Collection."),
      ]),
    ]);

    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(/June 23, 2026/);
    expect(blockHeadings()).toEqual(["Films", "People", "Studios", "Franchises"]);
    expect(within(block("People")).getByRole("heading", { level: 4 })).toHaveTextContent(
      /^Cast and crew changes$/,
    );
    expect(within(block("Studios")).getByRole("heading", { level: 4 })).toHaveTextContent(
      /^Studio and franchise changes$/,
    );
    // The Films block's groups are the feed's, a level down.
    expect(within(block("Films")).getByRole("heading", { level: 4 })).toHaveTextContent(
      "Film updates",
    );
    // Nothing below h4: the groups replaced the type headings (D-2).
    expect(screen.queryAllByRole("heading", { level: 5 })).toEqual([]);
    expect(screen.queryByText(/not yet reported/i)).toBeNull();
  });

  it("shows the Films heading on a day of title rows only", () => {
    renderDays([row("heat-2", "Heat 2", null, [evt("heat-date", "release_date", "Slipped.")])]);
    expect(blockHeadings()).toEqual(["Films"]);
  });

  it("renders rows without a `via` field as title rows, the day reading as it always has", () => {
    renderDays([
      row("heat-2", "Heat 2", undefined, [evt("heat-date", "release_date", "Slipped.")]),
      row("odyssey", "The Odyssey", undefined, [evt("ody-trailer", "trailer", "First trailer.")], {
        news_backed: true,
      }),
    ]);

    expect(blockHeadings()).toEqual(["Films"]);
    const films = block("Films");
    expect(within(films).getByText("Heat 2").closest("a")).toHaveAttribute("href", "/film/heat-2");
    expect(within(films).getByText("The Odyssey").closest("a")).toHaveAttribute(
      "href",
      "/film/odyssey",
    );
    expect(within(films).getByRole("heading", { level: 4, name: "In the news" })).toBeTruthy();
  });

  it("lists the Films block's films in the order the API sent, not by title", () => {
    // NEU-3069: the backend sends film order (most popular first), the feed's own; the page
    // sorts nothing, under In the news and in each other group alike.
    renderDays([
      row("zodiac", "Zodiac", null, [evt("z-news", "trailer", "Z trailer.")], {
        news_backed: true,
      }),
      row("arrival", "Arrival", null, [evt("a-news", "trailer", "A trailer.")], {
        news_backed: true,
      }),
      row("zodiac", "Zodiac", null, [evt("z-date", "release_date", "Z moved.")]),
      row("arrival", "Arrival", null, [evt("a-date", "release_date", "A moved.")]),
    ]);

    const films = block("Films");
    const filmLinks = (heading: HTMLElement) =>
      [...heading.parentElement!.querySelectorAll("a[href^='/film/']")].map((a) =>
        a.getAttribute("href"),
      );
    expect(
      filmLinks(within(films).getByRole("heading", { level: 4, name: "In the news" })),
    ).toEqual(["/film/zodiac", "/film/arrival"]);
    expect(
      filmLinks(within(films).getByRole("heading", { level: 4, name: "Film updates" })),
    ).toEqual(["/film/zodiac", "/film/arrival"]);
  });

  it("keeps a film reached only through an entity out of the Films block", () => {
    renderDays([
      row("heat-2", "Heat 2", null, [evt("heat-date", "release_date", "Slipped.")]),
      row("rama", "Rendezvous with Rama", villeneuve, [
        evt("rama-crew", "crew_attached", "Villeneuve will direct."),
      ]),
    ]);

    expect(within(block("Films")).queryByText("Rendezvous with Rama")).toBeNull();
    expect(within(block("People")).getByText("Rendezvous with Rama")).toBeInTheDocument();
  });

  it("shows a card reached two ways under both blocks", () => {
    renderDays([
      row("dune-3", "Dune Part Three", null, [cancel]),
      row("dune-3", "Dune Part Three", villeneuve, [cancel]),
    ]);

    expect(within(block("Films")).getByText(/The film has been canceled\./)).toBeInTheDocument();
    expect(within(block("People")).getByText(/The film has been canceled\./)).toBeInTheDocument();
  });

  it("de-duplicates the poster strip over a film present in two blocks", () => {
    renderDays([
      row("dune-3", "Dune Part Three", null, [cancel], { poster_path: "/dune.jpg" }),
      row("dune-3", "Dune Part Three", villeneuve, [cancel], { poster_path: "/dune.jpg" }),
      row("rama", "Rendezvous with Rama", villeneuve, [evt("rama-crew", "crew_attached", "X.")], {
        poster_path: "/rama.jpg",
      }),
    ]);

    expect(screen.getAllByRole("img", { name: "Dune Part Three poster" })).toHaveLength(1);
    // An entity-only film still has its poster in the strip (FB-7).
    expect(screen.getByRole("img", { name: "Rendezvous with Rama poster" })).toBeInTheDocument();
  });
});

describe("timeline poster strip (NEU-1533)", () => {
  const poster = (film_ref: string) => ({ poster_path: `/${film_ref}.jpg` });

  it("never folds a group: eight films show whole, all in the strip (NEU-3084 D-4)", () => {
    const refs = Array.from({ length: 8 }, (_, i) => `film-${i}`);
    renderDays(
      refs.map((ref) => row(ref, ref, null, [evt(`${ref}-c`, "casting", "Joins.")], poster(ref))),
    );
    const day = screen.getByText(/June 23, 2026/).closest("section")!;

    expect(within(day).queryByRole("button")).toBeNull();
    const { strip, body } = dayFilmLinks(day);
    expect(body).toEqual(refs.map((ref) => `/film/${ref}`));
    expect(strip).toEqual(body);
  });

  it("orders the strip as the day reads, block by block, and the body agrees", () => {
    renderDays([
      // Films: Film updates, then Cast and crew changes — not by title.
      row("alpha", "Alpha", null, [evt("al-cast", "casting", "A joins.")], poster("alpha")),
      // In Film updates and Cast and crew changes: one poster, at Film updates.
      row(
        "zeta",
        "Zeta",
        null,
        [evt("ze-date", "release_date", "Z moved."), evt("ze-cast", "casting", "Z joins.")],
        poster("zeta"),
      ),
      row("dune-3", "Dune Part Three", null, [cancel], poster("dune-3")),
      // People, In the news: after every Films row, though it is news-backed.
      row("beta", "Beta", villeneuve, [evt("be-cast", "casting", "B joins.")], {
        ...poster("beta"),
        news_backed: true,
      }),
      // Reached by title too: one poster, at its Films position.
      row("dune-3", "Dune Part Three", villeneuve, [cancel], poster("dune-3")),
      // Studios: one entity row, two lines, in film-title order.
      row(
        "yankee",
        "Yankee",
        legendary,
        [evt("ya-co", "company_attached", "Y.")],
        poster("yankee"),
      ),
      row("bravo", "Bravo", legendary, [evt("br-co", "company_attached", "B.")], poster("bravo")),
      row("no-art", "No Art", legendary, [evt("na-co", "company_attached", "N.")]),
    ]);
    const day = screen.getByText(/June 23, 2026/).closest("section")!;

    const { strip, body } = dayFilmLinks(day);
    expect(strip).toEqual([
      "/film/zeta",
      "/film/dune-3",
      "/film/alpha",
      "/film/beta",
      "/film/bravo",
      "/film/yankee",
    ]);
    expect(strip).toEqual(stripFromBody(body, ["/film/no-art"], MAX_DAY_POSTERS));
  });

  it("gives an entity-only day its strip (FB-7)", () => {
    renderDays([
      row(
        "rama",
        "Rendezvous with Rama",
        duneSaga,
        [evt("ra-co", "collection_attached", "R.")],
        poster("rama"),
      ),
    ]);
    const day = screen.getByText(/June 23, 2026/).closest("section")!;
    expect(dayFilmLinks(day).strip).toEqual(["/film/rama"]);
  });
});

describe("entity rows", () => {
  it.each([
    [villeneuve, "People", "/person/137427-denis-villeneuve"],
    [legendary, "Studios", "/studio/923-legendary-pictures"],
    [duneSaga, "Franchises", "/franchise/726871-dune-collection"],
  ])("headlines the row with the entity, linked to its page", (via, label, href) => {
    renderDays([row("dune-3", "Dune Part Three", via, [cancel])]);

    expect(within(block(label)).getByRole("link", { name: via.name! })).toHaveAttribute(
      "href",
      href,
    );
  });

  it("renders an entity the catalog cannot name as its type fallback, unlinked", () => {
    renderDays([
      row("dune-3", "Dune Part Three", { ...villeneuve, name: null, ref: null }, [cancel]),
    ]);

    const fallback = within(block("People")).getByText("A person you follow");
    expect(fallback.closest("a")).toBeNull();
    // The row still renders its line.
    expect(within(block("People")).getByText(/The film has been canceled\./)).toBeInTheDocument();
  });

  it("leads each line with its film, linked, then the summary", () => {
    renderDays([
      row(
        "rama",
        "Rendezvous with Rama",
        villeneuve,
        [evt("rama-crew", "crew_attached", "Villeneuve will direct.")],
        { news_backed: true },
      ),
    ]);

    const film = within(block("People")).getByText("Rendezvous with Rama").closest("a");
    expect(film).toHaveAttribute("href", "/film/rama");
    expect(film?.closest("p")).toHaveTextContent(/Rendezvous with Rama.*Villeneuve will direct\./);
  });

  it("stretches no link over an entity row: the name and each film keep their own (NEU-3088 D-4)", () => {
    renderDays([row("dune-3", "Dune Part Three", villeneuve, [cancel])]);

    const links = within(block("People")).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/person/137427-denis-villeneuve",
      "/film/dune-3",
    ]);
    for (const link of links) expect(link.className).not.toContain("after:inset-0");
  });

  it("merges one entity's cards across films into one row, a line per card", () => {
    renderDays([
      row("rama", "Rendezvous with Rama", villeneuve, [
        evt("rama-crew", "crew_attached", "Villeneuve will direct."),
      ]),
      row("dune-3", "Dune Part Three", villeneuve, [
        evt("dune-crew", "crew_attached", "Villeneuve returns to direct."),
      ]),
    ]);

    const people = block("People");
    expect(within(people).getAllByRole("link", { name: "Denis Villeneuve" })).toHaveLength(1);
    // Lines by film natural title.
    const films = within(people)
      .getAllByRole("link")
      .map((a) => a.getAttribute("href"))
      .filter((href) => href?.startsWith("/film/"));
    expect(films).toEqual(["/film/dune-3", "/film/rama"]);
  });

  it("keeps the beat and confidence pills under In the news", () => {
    renderDays([
      row(
        "rama",
        "Rendezvous with Rama",
        villeneuve,
        [
          evt("rama-crew", "crew_attached", "Villeneuve will direct.", {
            provenance: "story",
            confidence: "rumored",
          }),
        ],
        { news_backed: true },
      ),
    ]);

    const people = block("People");
    expect(within(people).getByText("Crew attached")).toBeInTheDocument();
    expect(within(people).getByText("unconfirmed")).toBeInTheDocument();
  });

  it("puts a person's role and a cancellation in two groups, dropping the pills (D-4)", () => {
    renderDays([
      row("dune-3", "Dune Part Three", villeneuve, [
        cancel,
        evt("dune-left", "crew_removed", "Villeneuve leaves the film."),
        evt("dune-joined", "casting", "Villeneuve joins the cast as himself."),
      ]),
    ]);

    const people = block("People");
    expect(
      within(people)
        .getAllByRole("heading", { level: 4 })
        .map((h) => h.textContent),
    ).toEqual(["Film updates", "Cast and crew changes"]);
    for (const pill of ["Casting", "Crew departure", "Canceled", "confirmed", "unconfirmed"]) {
      expect(within(people).queryByText(pill)).toBeNull();
    }
    // Each group holds only its own lines, joins and leaves together; the cancellation is a
    // confirmed film update, never under "not verified".
    const cast = within(people).getByRole("heading", {
      level: 4,
      name: "Cast and crew changes",
    }).parentElement!;
    expect(within(cast).getByText(/Villeneuve leaves the film\./)).toBeInTheDocument();
    expect(within(cast).getByText(/Villeneuve joins the cast/)).toBeInTheDocument();
    expect(within(cast).getByText("Listed on TMDB, not verified")).toBeInTheDocument();
    expect(within(cast).queryByText(/The film has been canceled\./)).toBeNull();
    const film = within(people).getByRole("heading", {
      level: 4,
      name: "Film updates",
    }).parentElement!;
    expect(within(film).getByText(/The film has been canceled\./)).toBeInTheDocument();
    expect(within(film).getByText("From TMDB")).toBeInTheDocument();
  });

  it("keeps the beat pill under Other updates", () => {
    renderDays([
      row("dune-3", "Dune Part Three", villeneuve, [
        evt("dune-look", "first_look", "A first look is out."),
      ]),
    ]);

    const other = within(block("People")).getByRole("heading", {
      level: 4,
      name: "Other updates",
    }).parentElement!;
    expect(within(other).getByText("First look")).toBeInTheDocument();
  });

  it("puts a followed studio's change in Studio and franchise changes", () => {
    renderDays([
      row("dune-3", "Dune Part Three", legendary, [
        evt("dune-co-left", "company_removed", "Legendary leaves."),
      ]),
    ]);

    expect(
      within(block("Studios"))
        .getAllByRole("heading", { level: 4 })
        .map((h) => h.textContent),
    ).toEqual(["Studio and franchise changes"]);
  });

  it("credits JustWatch on the Films block's row that names providers, and only there (D-8)", () => {
    renderDays([
      row("dune-3", "Dune Part Three", null, [
        evt("dune-avail", "now_available", "Now streaming on Max."),
        evt("dune-cast", "casting", "Zendaya joins."),
      ]),
    ]);

    const films = block("Films");
    const filmUpdates = within(films).getByRole("heading", {
      level: 4,
      name: "Film updates",
    }).parentElement!;
    expect(within(filmUpdates).getByText(/Availability from JustWatch/)).toBeInTheDocument();
    const cast = within(films).getByRole("heading", {
      level: 4,
      name: "Cast and crew changes",
    }).parentElement!;
    expect(within(cast).queryByText(/JustWatch/)).toBeNull();
    expect(screen.getAllByText(/Availability from JustWatch/)).toHaveLength(1);
  });

  it("never credits JustWatch under an entity block", () => {
    renderDays([
      row("dune-3", "Dune Part Three", villeneuve, [
        evt("dune-avail", "now_available", "Now streaming on Max."),
      ]),
    ]);

    expect(within(block("People")).getByText(/Now streaming on Max\./)).toBeInTheDocument();
    expect(screen.queryByText(/justwatch/i)).toBeNull();
  });
});

describe("the smaller-roles line (NEU-3087, UX-21)", () => {
  it("is never on My feed, even under Cast and crew changes", () => {
    renderDays([
      row("dune-3", "Dune Part Three", villeneuve, [
        evt("dune-casting", "casting", "Villeneuve attached as director."),
      ]),
      row("heat-2", "Heat 2", null, [evt("heat-cast", "casting", "Adam Driver joins the cast.")]),
    ]);
    expect(
      screen.getAllByRole("heading", { name: "Cast and crew changes" }).length,
    ).toBeGreaterThan(0);
    expect(screen.queryByRole("link", { name: SMALLER_ROLES_LINK })).toBeNull();
  });
});
