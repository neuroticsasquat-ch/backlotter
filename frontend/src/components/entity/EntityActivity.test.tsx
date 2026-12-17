import { useEffect, useState } from "react";
import { createRoutesStub } from "react-router";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { entityEventsHandler, makeEvent } from "@/test/msw/entity-events";
import type { EntityEvent, EntityEventsPage } from "@/api/types";
import { ACTIVITY_EMPTY, EntityActivitySection } from "@/components/entity/EntityActivity";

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

/** One card told by its summary, published at `at`. Its beat is dated the same instant, so no
 *  card discloses a "first seen" date and the only dates on screen are the day headings. */
function card(summary: string, at: string, overrides: Partial<EntityEvent> = {}): EntityEvent {
  return makeEvent({
    event_id: `id-${summary}`,
    summary,
    created_at: at,
    occurred_at: at,
    ...overrides,
  });
}

/** The text of every heading at `level`, in document order. */
function headings(level: number, within_: HTMLElement = document.body) {
  return within(within_)
    .queryAllByRole("heading", { level })
    .map((h) => h.textContent);
}

/** The cards under the heading named `name`: the list items of the block that heading opens. */
function cardsUnder(name: string, level: number, within_: HTMLElement = document.body) {
  const heading = within(within_).getByRole("heading", { name, level });
  return within(heading.parentElement as HTMLElement).getAllByRole("listitem");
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
    return <EntityActivitySection {...props} />;
  }
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([{ path: "/e", Component: Harness }]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/e"]} />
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

    const section = (await screen.findByRole("heading", { name: "Recent activity" }))
      .parentElement as HTMLElement;
    const cards = within(section).getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    expect(within(cards[0]).getByText(/Card 0/)).toBeInTheDocument();
    expect(within(cards[1]).getByText(/Card 1/)).toBeInTheDocument();
    // The event's own type, drawn by the card the film page uses — the reader
    // sees the card a follow would deliver, not a preview of one.
    expect(within(cards[0]).getByText("Casting")).toBeInTheDocument();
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

  it("groups the cards under a heading per day they were published, newest day first", async () => {
    // NEU-3051: the day is said once, over its cards, as on the feed and the film page. It was
    // a date line on every card.
    renderSection(
      {
        items: [
          card("LATE", "2026-09-20T18:00:00Z"),
          card("EARLY", "2026-09-20T09:00:00Z"),
          card("DAY_BEFORE", "2026-09-19T12:00:00Z"),
        ],
        next_cursor: null,
      },
      "company",
    );

    await screen.findByText(/LATE/);
    expect(headings(3)).toEqual(["Sunday, September 20, 2026", "Saturday, September 19, 2026"]);
    const sunday = screen.getByRole("heading", { name: "Sunday, September 20, 2026" })
      .parentElement as HTMLElement;
    expect(within(sunday).getAllByRole("listitem")).toHaveLength(2);
    for (const item of screen.getAllByRole("listitem")) {
      expect(within(item).queryByText(/September/)).not.toBeInTheDocument();
    }
  });

  it("leads a day with In the news and files the rest in their update groups", async () => {
    renderSection(
      {
        items: [
          card("TMDB_ONLY", "2026-09-20T18:00:00Z", { news_backed: false }),
          card("IN_TRADES", "2026-09-20T09:00:00Z", { news_backed: true }),
        ],
        next_cursor: null,
      },
      "person",
    );

    await screen.findByText(/IN_TRADES/);
    // In the news first, though its card is the older of the two.
    expect(headings(4)).toEqual(["In the news", "Cast and crew changes"]);
    expect(within(cardsUnder("In the news", 4)[0]).getByText(/IN_TRADES/)).toBeInTheDocument();
    expect(
      within(cardsUnder("Cast and crew changes", 4)[0]).getByText(/TMDB_ONLY/),
    ).toBeInTheDocument();
    // The trust note does the help paragraph's job (D-7), and nothing says Not yet reported.
    expect(screen.getByText("Listed on TMDB, not verified")).toBeInTheDocument();
    expect(screen.queryByText(/not yet reported/i)).not.toBeInTheDocument();
  });

  it("renders only the groups a day has cards for", async () => {
    // An empty group is silence, never a placeholder (CONTEXT.md **Update group**).
    renderSection(
      {
        items: [
          card("IN_TRADES", "2026-09-20T09:00:00Z", { news_backed: true }),
          card("TMDB_ONLY", "2026-09-19T09:00:00Z", { news_backed: false }),
        ],
        next_cursor: null,
      },
      "franchise",
    );

    await screen.findByText(/IN_TRADES/);
    const day = (name: string) =>
      screen.getByRole("heading", { name }).parentElement as HTMLElement;
    expect(headings(4, day("Sunday, September 20, 2026"))).toEqual(["In the news"]);
    expect(headings(4, day("Saturday, September 19, 2026"))).toEqual(["Cast and crew changes"]);
  });

  it("files uncovered cards by update group and drops the pills the headings replace", async () => {
    // D-5 and D-6: no confidence pill outside In the news, and Film updates and Cast and crew
    // changes name the kind, so no beat pill beneath them. Other updates names nothing and
    // keeps it. Rumored, so a confidence badge would show if the group allowed one (NEU-3074).
    const uncovered = (summary: string, hour: number, event_type: string) =>
      card(summary, `2026-09-20T${hour}:00:00Z`, {
        event_type,
        news_backed: false,
        confidence: "rumored",
      });
    renderSection(
      {
        items: [
          uncovered("ODD", 15, "first_look"),
          uncovered("AXED", 14, "canceled"),
          uncovered("LEFT", 13, "cast_removed"),
          uncovered("JOINED", 12, "casting"),
        ],
        next_cursor: null,
      },
      "person",
    );

    await screen.findByText(/JOINED/);
    expect(headings(4)).toEqual(["Film updates", "Cast and crew changes", "Other updates"]);
    expect(headings(5)).toEqual([]);

    const [left, joined] = cardsUnder("Cast and crew changes", 4);
    expect(within(joined).getByText(/JOINED/)).toBeInTheDocument();
    expect(within(joined).queryByText("Casting")).not.toBeInTheDocument();
    expect(within(joined).queryByText("unconfirmed")).not.toBeInTheDocument();
    // Still named and linked: the title line is the entity page's, not a pill.
    expect(
      within(joined).getByRole("link", { name: `The Odyssey ${PARENTHETICAL}` }),
    ).toBeInTheDocument();

    expect(within(left).getByText(/LEFT/)).toBeInTheDocument();
    expect(within(left).queryByText("Cast departure")).not.toBeInTheDocument();

    const [axed] = cardsUnder("Film updates", 4);
    expect(within(axed).getByText(/AXED/)).toBeInTheDocument();
    expect(within(axed).queryByText("Canceled")).not.toBeInTheDocument();

    const [odd] = cardsUnder("Other updates", 4);
    expect(within(odd).getByText("First look")).toBeInTheDocument();
    expect(within(odd).queryByText("unconfirmed")).not.toBeInTheDocument();
  });

  it("keeps both pills on a card under In the news", async () => {
    renderSection(
      {
        items: [
          card("IN_TRADES", "2026-09-20T09:00:00Z", { news_backed: true, confidence: "rumored" }),
        ],
        next_cursor: null,
      },
      "company",
    );

    const [covered] = await screen.findAllByRole("listitem");
    expect(within(covered).getByText("Casting")).toBeInTheDocument();
    expect(within(covered).getByText("unconfirmed")).toBeInTheDocument();
    // In the news carries no trust note: each line names its outlet.
    expect(headings(4)).toEqual(["In the news"]);
    expect(screen.queryByText(/TMDB/)).not.toBeInTheDocument();
  });

  it("shows a day that continues onto the next page once", async () => {
    // The list is keyset-paged and the day at the boundary is usually on both sides of it.
    // Load more appends; the day must not get a second heading for its second half.
    const events = [
      card("A", "2026-09-20T12:00:00Z"),
      card("B", "2026-09-19T18:00:00Z"),
      card("C", "2026-09-19T09:00:00Z", { news_backed: false }),
      card("D", "2026-09-18T12:00:00Z"),
    ];
    server.use(entityEventsHandler("company", events));
    renderSection({ items: events.slice(0, 2), next_cursor: "2" }, "company");

    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));

    await screen.findByText(/D$/);
    expect(headings(3)).toEqual([
      "Sunday, September 20, 2026",
      "Saturday, September 19, 2026",
      "Friday, September 18, 2026",
    ]);
    const saturday = screen.getByRole("heading", { name: "Saturday, September 19, 2026" })
      .parentElement as HTMLElement;
    expect(headings(4, saturday)).toEqual(["In the news", "Cast and crew changes"]);
    expect(within(saturday).getAllByRole("listitem")).toHaveLength(2);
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
    await screen.findByRole("heading", { name: "Recent activity" });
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
    await screen.findByRole("heading", { name: "Recent activity" });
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

  it("says nothing has happened yet rather than hiding the section", async () => {
    // The section is an argument for the button above it, so an entity with no cards still
    // gets a sentence: "we have nothing on them yet" is real information to someone deciding
    // whether to follow.
    renderSection({ items: [], next_cursor: null }, "franchise");
    expect(await screen.findByText(ACTIVITY_EMPTY)).toBeInTheDocument();
    expect(screen.queryByRole("listitem")).not.toBeInTheDocument();
    // No group, so no trust note either.
    expect(screen.queryByText(/TMDB/)).not.toBeInTheDocument();
  });
});
