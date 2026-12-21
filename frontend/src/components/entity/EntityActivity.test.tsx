import { useEffect, useState } from "react";
import { Link, createRoutesStub } from "react-router";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { entityEventsHandler, makeEvent } from "@/test/msw/entity-events";
import type { EntityEvent, EntityEventsPage } from "@/api/types";
import { EntityActivitySection } from "@/components/entity/EntityActivity";
import { UPDATE_SOURCES_LABEL, UPDATE_SOURCES_TITLE } from "@/components/feed/UpdateSourcesInfo";

/** The parenthetical every card built by `makeEvent` carries unless a test overrides its
 *  parts: the fixture's country, director and year, as the feed would write them. */
const PARENTHETICAL = "(USA, Dir: Christopher Nolan, 2026)";

/** `n` cards, newest first as the backend orders them, each distinguishable by its summary
 *  and each on a film of its own, as an entity's cards are. */
function stream(n: number) {
  return Array.from({ length: n }, (_, i) =>
    makeEvent({
      event_id: `e${i}111111-1111-4111-8111-111111111111`,
      summary: `Card ${i}`,
      film_ref: `${100 + i}-film-${i}`,
      film_title: `Film ${i}`,
      created_at: `2026-09-${String(20 - i).padStart(2, "0")}T10:00:00Z`,
      occurred_at: `2026-09-${String(20 - i).padStart(2, "0")}T10:00:00Z`,
    }),
  );
}

/** One card told by its summary, published at `at` and dated the same instant unless
 *  `overrides` says otherwise. */
function card(summary: string, at: string, overrides: Partial<EntityEvent> = {}): EntityEvent {
  return makeEvent({
    event_id: `id-${summary}`,
    summary,
    created_at: at,
    occurred_at: at,
    ...overrides,
  });
}

/** Each row's sentence, in page order. */
function sentences() {
  return screen
    .getAllByRole("listitem")
    .map((li) => li.querySelector("article > p:nth-of-type(2)")?.textContent);
}

function firstPage(events: ReturnType<typeof stream>, size: number): EntityEventsPage {
  return {
    items: events.slice(0, size),
    next_cursor: events.length > size ? String(size) : null,
  };
}

type SectionProps = {
  kind: "person" | "company" | "franchise";
  entityRef: string;
  initial: EntityEventsPage;
};

/**
 * Render the section once and keep that instance mounted.
 *
 * `navigateTo` swaps its props in place rather than re-rendering a fresh tree, because that is
 * what a same-route navigation does: the header's `SearchBox` can send a reader from one person
 * page straight to another, and React Router reuses the route component across it. A test that
 * rendered a second tree would unmount the first and pass whatever the component did with its
 * state, which is the bug it is meant to catch.
 */
function renderSection(
  initial: EntityEventsPage,
  kind: SectionProps["kind"],
  entityRef = "525-christopher-nolan",
  { path = "/e", linkHash }: { path?: string; linkHash?: string } = {},
) {
  // The setter is published from an effect rather than assigned during render: writing to an
  // outer binding mid-render is the side effect oxlint's react(globals) rule refuses, and the
  // effect has run by the time any test awaits its first card.
  const handle: { update?: (props: SectionProps) => void } = {};
  function Harness() {
    const [props, setProps] = useState<SectionProps>({ kind, entityRef, initial });
    useEffect(() => {
      handle.update = setProps;
    }, []);
    return (
      <>
        {linkHash && <Link to={{ hash: linkHash }}>Go to update</Link>}
        <EntityActivitySection {...props} />
      </>
    );
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([{ path: "/e", Component: Harness }]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={[path]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return {
    navigateTo(next: EntityEventsPage, nextRef: string) {
      act(() => handle.update?.({ kind, entityRef: nextRef, initial: next }));
    },
  };
}

describe("EntityActivitySection", () => {
  it("renders the loader's first page as cards, newest first", async () => {
    const events = stream(2);
    renderSection(firstPage(events, 2), "person");

    const section = (await screen.findByRole("heading", { name: /^Recent activity/ })).closest(
      "section",
    ) as HTMLElement;
    const cards = within(section).getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByText(/Card 0/)).toBeInTheDocument();
    expect(within(cards[1]).getByText(/Card 1/)).toBeInTheDocument();
    // The row the film page draws, with no type label (NEU-3085 D-6).
    expect(within(cards[0]).queryByText("Casting")).not.toBeInTheDocument();
  });

  it("names each card's film and links it to the film's page", async () => {
    // NEU-3049: a summary is written to sit under its film ("… is now listed in the crew."), and this
    // list has no film heading — so without the title the reader cannot tell which film a card
    // is about, and has nowhere to go to find out.
    renderSection(firstPage(stream(2), 2), "person");

    const cards = await screen.findAllByRole("listitem");
    expect(within(cards[0]).getByRole("link", { name: `Film 0 ${PARENTHETICAL}` })).toHaveAttribute(
      "href",
      "/film/100-film-0",
    );
    expect(within(cards[1]).getByRole("link", { name: `Film 1 ${PARENTHETICAL}` })).toHaveAttribute(
      "href",
      "/film/101-film-1",
    );
  });

  it("writes each film's title with the feed's title parenthetical", async () => {
    // NEU-3050: many of these films are untitled or share a title with an older film, so the
    // bare title often does not say which film a card is about. The feed's formatter, so the
    // caps and the arc-stage fallback are the feed's.
    renderSection(
      {
        items: [
          makeEvent({
            film_ref: "375262-the-favourite",
            film_title: "The Favourite",
            production_countries: ["Ireland", "UK", "USA", "France"],
            directors: ["Yorgos Lanthimos"],
            release_year: 2027,
          }),
          makeEvent({
            event_id: "e7777777-7777-4777-8777-777777777777",
            film_ref: "9-untitled",
            film_title: "Untitled",
            production_countries: [],
            directors: [],
            release_year: null,
            arc_stage: "in_development",
          }),
        ],
        next_cursor: null,
      },
      "company",
    );

    const [full, bare] = await screen.findAllByRole("listitem");
    // Capped at three countries, as on the feed row.
    expect(
      within(full).getByRole("link", {
        name: "The Favourite (Ireland/UK/USA +1, Dir: Yorgos Lanthimos, 2027)",
      }),
    ).toHaveAttribute("href", "/film/375262-the-favourite");
    expect(
      within(bare).getByRole("link", { name: "Untitled (In development)" }),
    ).toBeInTheDocument();
  });

  it("writes the title alone for a card that carries no parenthetical parts", async () => {
    // The API deploys before the Worker and nothing validates the payload, so a card from an
    // API older than NEU-3050 names its film and nothing more. An empty "()" would read as a
    // rendering bug, and so would a stage invented for a film the card says nothing about.
    renderSection(
      {
        items: [
          makeEvent({
            film_title: "Slayground",
            production_countries: undefined,
            directors: undefined,
            release_year: undefined,
            arc_stage: undefined,
          }),
        ],
        next_cursor: null,
      },
      "person",
    );

    expect(await screen.findByRole("link", { name: "Slayground" })).toBeInTheDocument();
  });

  it("draws a card with no film to link to as a plain card", async () => {
    // Nothing validates these payloads at runtime, and the API deploys before the Worker, so a
    // card from an API older than NEU-3049 has neither field. It must still be a card — and a
    // title with no ref is no better than neither, since there is nowhere to send the reader.
    renderSection(
      {
        items: [
          makeEvent({ summary: "OLD_API_CARD", film_ref: undefined, film_title: undefined }),
          makeEvent({
            event_id: "e7777777-7777-4777-8777-777777777777",
            summary: "TITLE_ONLY_CARD",
            film_ref: undefined,
          }),
        ],
        next_cursor: null,
      },
      "company",
    );

    expect(await screen.findByText(/OLD_API_CARD/)).toBeInTheDocument();
    expect(screen.getByText(/TITLE_ONLY_CARD/)).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("lists rows by the day each happened, newest first, under no heading but its own", async () => {
    // NEU-3085 D-1, D-2: the API sends them latest-published first; the page orders by
    // `occurred_at`, with no day or group heading.
    renderSection(
      {
        items: [
          card("PUBLISHED_LAST", "2026-09-24T10:00:00Z", { occurred_at: "2026-09-19T10:00:00Z" }),
          card("NEWEST", "2026-09-20T18:00:00Z", { news_backed: false }),
          card("OLDEST", "2026-09-18T12:00:00Z"),
        ],
        next_cursor: null,
      },
      "company",
    );

    await screen.findByText(/NEWEST/);
    expect(sentences()).toEqual(["NEWEST", "PUBLISHED_LAST", "OLDEST"]);
    expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "Recent activity (3)",
    ]);
    expect(screen.queryByText("In the news")).not.toBeInTheDocument();
    expect(screen.queryByText("Cast and crew changes")).not.toBeInTheDocument();
  });

  it("dates a row by the day it happened, with its year, and gives no second date", async () => {
    renderSection(
      {
        items: [card("LATE_CARD", "2026-09-24T10:00:00Z", { occurred_at: "2026-09-20T10:00:00Z" })],
        next_cursor: null,
      },
      "company",
    );

    const [row] = await screen.findAllByRole("listitem");
    const times = row.querySelectorAll("time");
    expect(times).toHaveLength(1);
    expect(times[0]).toHaveAttribute("dateTime", "2026-09-20T10:00:00Z");
    expect(times[0]).toHaveTextContent("Sep 20, 2026");
    expect(row).not.toHaveTextContent(/Sep 24|first seen/);
  });

  it("gives each row its source: its outlets, or its group's trust note", async () => {
    renderSection(
      {
        items: [
          card("IN_TRADES", "2026-09-20T15:00:00Z", {
            sources: [
              { url: "https://v.test/a", source: "Variety", title: "A", published_at: null },
            ],
          }),
          card("NO_OUTLETS", "2026-09-20T14:00:00Z"),
          card("AXED", "2026-09-20T13:00:00Z", { event_type: "canceled", news_backed: false }),
          card("JOINED", "2026-09-20T12:00:00Z", { news_backed: false }),
          card("ODD", "2026-09-20T11:00:00Z", { event_type: "first_look", news_backed: false }),
        ],
        next_cursor: null,
      },
      "person",
    );

    await screen.findByText(/JOINED/);
    const dateLines = screen
      .getAllByRole("listitem")
      .map((li) => li.querySelector("time")?.parentElement?.textContent);
    expect(dateLines).toEqual([
      "Sep 20, 2026 · Variety",
      "Sep 20, 2026",
      "Sep 20, 2026 · From TMDB",
      "Sep 20, 2026 · Listed on TMDB, not verified",
      "Sep 20, 2026 · Listed on TMDB, not verified",
    ]);
    expect(screen.getByRole("link", { name: "Variety" })).toHaveAttribute(
      "href",
      "https://v.test/a",
    );
  });

  it("badges an unconfirmed trade story before its sentence, and nothing else", async () => {
    renderSection(
      {
        items: [
          card("RUMOR", "2026-09-20T12:00:00Z", { confidence: "rumored" }),
          card("TMDB_RUMOR", "2026-09-20T11:00:00Z", {
            confidence: "rumored",
            news_backed: false,
          }),
        ],
        next_cursor: null,
      },
      "company",
    );

    const [rumor, tmdb] = await screen.findAllByRole("listitem");
    const sentence = within(rumor).getByText(/RUMOR/);
    expect(sentence.firstElementChild).toHaveTextContent("unconfirmed");
    expect(within(tmdb).queryByText("unconfirmed")).not.toBeInTheDocument();
    expect(screen.queryByText("Casting")).not.toBeInTheDocument();
  });

  it("places the rows Load more adds in date order, each once", async () => {
    // Pages arrive latest-published first, so a row on page 2 can have happened after one on
    // page 1; the page sorts everything it has loaded.
    const events = [
      card("A", "2026-09-24T12:00:00Z", { occurred_at: "2026-09-20T12:00:00Z" }),
      card("B", "2026-09-23T12:00:00Z", { occurred_at: "2026-09-18T12:00:00Z" }),
      card("C", "2026-09-22T12:00:00Z", { occurred_at: "2026-09-19T12:00:00Z" }),
      card("D", "2026-09-21T12:00:00Z", { occurred_at: "2026-09-17T12:00:00Z" }),
    ];
    server.use(entityEventsHandler("company", events));
    renderSection({ items: events.slice(0, 2), next_cursor: "2" }, "company");

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));

    await screen.findByText(/^D$/);
    expect(sentences()).toEqual(["A", "C", "B", "D"]);
  });

  it("appends the next page on Load more and drops the button at the end", async () => {
    const events = stream(3);
    server.use(entityEventsHandler("person", events));
    renderSection({ items: events.slice(0, 2), next_cursor: "2" }, "person");

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));

    expect(await screen.findByText(/Card 2/)).toBeInTheDocument();
    expect(screen.getByText(/Card 0/)).toBeInTheDocument();
    // The appended page is fetched browser-side, by a different call than the loader's first
    // page — its cards name their films too.
    expect(screen.getByRole("link", { name: `Film 2 ${PARENTHETICAL}` })).toHaveAttribute(
      "href",
      "/film/102-film-2",
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument(),
    );
  });

  it("asks the right route for a studio's next page", async () => {
    // The three kinds differ only in the path, and a franchise's is `/collections` — the one
    // place the on-screen word and the URL disagree (EF-19). MSW answers only `/companies`
    // here, so a section that asked anywhere else would fail on an unhandled request.
    const events = stream(2);
    server.use(entityEventsHandler("company", events));
    renderSection({ items: events.slice(0, 1), next_cursor: "1" }, "company");

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByText(/Card 1/)).toBeInTheDocument();
  });

  it("offers no Load more when the first page is the last one", async () => {
    renderSection(firstPage(stream(1), 1), "person");
    await screen.findByRole("heading", { name: /^Recent activity/ });
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("swaps the stream when the loader hands over a different entity's page", async () => {
    // Same-route navigation keeps this component mounted, so state seeded from the first
    // entity's page has to be dropped when the second's arrives — otherwise the new page
    // paints the old entity's cards, and "Load more" appends the new entity's page 2 under
    // them.
    const first = makeEvent({ summary: "NOLAN_CARD" });
    const second = makeEvent({
      event_id: "e9999999-9999-4999-8999-999999999999",
      summary: "VILLENEUVE_CARD",
    });
    const view = renderSection({ items: [first], next_cursor: null }, "person");
    expect(await screen.findByText(/NOLAN_CARD/)).toBeInTheDocument();

    view.navigateTo({ items: [second], next_cursor: null }, "1032-denis-villeneuve");

    expect(await screen.findByText(/VILLENEUVE_CARD/)).toBeInTheDocument();
    expect(screen.queryByText(/NOLAN_CARD/)).not.toBeInTheDocument();
  });

  it("re-offers Load more when the new entity has a next page and the old one did not", async () => {
    const view = renderSection({ items: [makeEvent()], next_cursor: null }, "person");
    await screen.findByRole("heading", { name: /^Recent activity/ });
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();

    view.navigateTo(
      {
        items: [makeEvent({ event_id: "e8888888-8888-4888-8888-888888888888" })],
        next_cursor: "1",
      },
      "1032-denis-villeneuve",
    );

    expect(await screen.findByRole("button", { name: "Load more" })).toBeInTheDocument();
  });

  it("explains the update groups from one info button after the count (NEU-3086, D-2)", async () => {
    renderSection(firstPage(stream(3), 3), "company");
    const heading = await screen.findByRole("heading", { name: "Recent activity (3)" });
    const buttons = screen.getAllByRole("button", { name: UPDATE_SOURCES_LABEL });
    expect(buttons).toHaveLength(1);
    expect(heading.nextElementSibling).toBe(buttons[0]);

    // No In the news heading here to name the first entry after (NEU-3085 D-10).
    await userEvent.click(buttons[0]);
    const panel = screen.getByRole("dialog", { name: UPDATE_SOURCES_TITLE });
    expect(
      within(panel)
        .getAllByRole("term")
        .map((t) => t.textContent),
    ).toEqual(["A linked outlet", "From TMDB", "Listed on TMDB, not verified"]);
  });

  it("renders nothing for an entity with no cards", async () => {
    // NEU-3070 D-9: an empty section does not show. The page says so once, when it has nothing
    // at all (`EntityPageBody`).
    // The link renders beside the section, so finding it proves the route has rendered.
    renderSection({ items: [], next_cursor: null }, "franchise", undefined, { linkHash: "x" });
    await screen.findByRole("link", { name: "Go to update" });
    expect(document.querySelector("section")).toBeNull();
    expect(screen.queryByRole("heading", { name: /^Recent activity/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: UPDATE_SOURCES_LABEL })).toBeNull();
  });

  describe("the fold (NEU-3070 D-6 to D-8)", () => {
    /** The cards a reader can see, told by their summaries. */
    const shownCards = () =>
      screen.getAllByRole("listitem").map((li) => li.textContent?.match(/Card \d+/)?.[0]);

    it("counts the cards in its heading when it has them all", async () => {
      renderSection(firstPage(stream(3), 3), "person");
      expect(
        await screen.findByRole("heading", { name: "Recent activity (3)" }),
      ).toBeInTheDocument();
    });

    it("does not fold 7 cards, and folds 8 to the five newest", async () => {
      renderSection(firstPage(stream(7), 7), "person");
      await screen.findByRole("heading", { name: /^Recent activity/ });
      expect(screen.getAllByRole("listitem")).toHaveLength(7);
      expect(screen.queryByRole("button", { name: /Show all/ })).not.toBeInTheDocument();
    });

    it("shows the five newest of 8, then all of them on Show all", async () => {
      renderSection(firstPage(stream(8), 8), "person");
      await screen.findByRole("heading", { name: "Recent activity (8)" });
      expect(shownCards()).toEqual(["Card 0", "Card 1", "Card 2", "Card 3", "Card 4"]);

      const button = screen.getByRole("button", { name: "Show all 8" });
      expect(button).toHaveAttribute("aria-expanded", "false");
      await userEvent.click(button);

      expect(screen.getAllByRole("listitem")).toHaveLength(8);
      expect(screen.getByRole("button", { name: "Show fewer" })).toHaveAttribute(
        "aria-expanded",
        "true",
      );
    });

    it("keeps every folded card in the HTML, hidden", async () => {
      renderSection(firstPage(stream(8), 8), "person");
      await screen.findByRole("heading", { name: /^Recent activity/ });
      const items = document.querySelectorAll("li");
      expect(items).toHaveLength(8);
      expect([...items].filter((li) => li.hidden)).toHaveLength(3);
    });

    it("folds in date order, not the order the API sent", async () => {
      // Published newest first, but happened oldest first: the five shown are the last five
      // the API sent.
      const events = [0, 1, 2, 3, 4, 5, 6, 7].map((i) =>
        card(`Card ${i}`, `2026-09-${20 - i}T10:00:00Z`, {
          occurred_at: `2026-08-${10 + i}T10:00:00Z`,
        }),
      );
      renderSection({ items: events, next_cursor: null }, "company");
      await screen.findByRole("button", { name: "Show all 8" });
      expect(shownCards()).toEqual(["Card 7", "Card 6", "Card 5", "Card 4", "Card 3"]);
    });

    /** `stream`'s card `i` as a URL hash names it. */
    const anchor = (i: number) => `event-e${i}111111-1111-4111-8111-111111111111`;

    it("opens the fold and lands on a folded card named in the URL on load", async () => {
      const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
      renderSection(firstPage(stream(8), 8), "person", undefined, { path: `/e#${anchor(7)}` });
      await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(8));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
      expect(scroll.mock.contexts[0]).toBe(document.getElementById(anchor(7)));
    });

    it("opens the fold from a link on the page, and again after Show fewer", async () => {
      const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
      renderSection(firstPage(stream(8), 8), "person", undefined, { linkHash: anchor(6) });
      const link = await screen.findByRole("link", { name: "Go to update" });

      await userEvent.click(link);
      await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(8));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));

      await userEvent.click(screen.getByRole("button", { name: "Show fewer" }));
      expect(screen.getAllByRole("listitem")).toHaveLength(5);

      await userEvent.click(link);
      await waitFor(() => expect(screen.getAllByRole("listitem")).toHaveLength(8));
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(2));
    });

    it("leaves the fold alone for a card already shown", async () => {
      const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
      renderSection(firstPage(stream(8), 8), "person", undefined, { path: `/e#${anchor(1)}` });
      await screen.findByRole("button", { name: "Show all 8" });
      expect(screen.getAllByRole("listitem")).toHaveLength(5);
      expect(scroll).not.toHaveBeenCalled();
    });

    it("gives no count past a full page, and offers Load more only while open", async () => {
      const events = stream(12);
      server.use(entityEventsHandler("person", events));
      renderSection({ items: events.slice(0, 10), next_cursor: "10" }, "person");

      expect(await screen.findByRole("heading", { name: "Recent activity" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole("button", { name: "Show all" }));
      await userEvent.click(screen.getByRole("button", { name: "Load more" }));

      expect(await screen.findByText(/Card 11/)).toBeInTheDocument();
      expect(screen.getAllByRole("listitem")).toHaveLength(12);
      expect(screen.getByRole("heading", { name: "Recent activity (12)" })).toBeInTheDocument();
    });
  });
});
