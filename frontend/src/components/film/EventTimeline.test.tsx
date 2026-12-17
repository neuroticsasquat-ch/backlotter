import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Link, RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/components/AuthContext";
import { EventTimeline } from "@/components/film/EventTimeline";
import { UPDATE_SOURCES_LABEL, UPDATE_SOURCES_TITLE } from "@/components/feed/UpdateSourcesInfo";
import type { FilmDayGroup, FilmEvent } from "@/api/types";

let seq = 0;

function makeEvent(overrides: Partial<FilmEvent>): FilmEvent {
  return {
    event_id: `evt-${++seq}`,
    event_type: "casting",
    confidence: "confirmed",
    created_at: "2025-01-01T00:00:00Z",
    occurred_at: "2025-01-01T00:00:00Z",
    summary: "Summary.",
    summary_edited: false,
    status: "published",
    superseded_by: null,
    video_key: null,
    provenance: "story",
    sources: [],
    ...overrides,
  };
}

/** An update that happened, and was carded, at `iso`. */
const at = (iso: string) => ({ created_at: iso, occurred_at: iso });

function makeDayGroup(day: string, heading: string, events: FilmEvent[]): FilmDayGroup {
  return {
    day,
    heading,
    news_events: events,
    tmdb_events: [],
  };
}

/** Renders EventTimeline inside the full provider stack, at `path` (which may carry a hash),
 *  under a link to `linkHash` when one is given. */
function renderTimeline(dayGroups: FilmDayGroup[], path = "/", linkHash?: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      {
        path: "/",
        element: (
          <>
            {linkHash && <Link to={{ hash: linkHash }}>Go to update</Link>}
            <EventTimeline dayGroups={dayGroups} />
          </>
        ),
      },
    ],
    { initialEntries: [path] },
  );
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("EventTimeline", () => {
  it("renders no section at all when there are no updates (D-9)", async () => {
    const { container } = renderTimeline([]);
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it("is an open section with its count in the heading (D-7)", async () => {
    const { container } = renderTimeline([
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [makeEvent({ summary: "One." })]),
    ]);
    expect(await screen.findByRole("heading", { level: 2, name: "Latest updates" })).toBeVisible();
    expect(screen.getByText("(1)")).toBeInTheDocument();
    expect(container.querySelector("details")).toBeNull();
  });

  it("lists every update in one flat list, newest first by the day it happened (NEU-3085)", async () => {
    // The API files each day's updates by `occurred_at` already; the page joins the days and
    // both lists, so a TMDB update that happened later sorts above an older trade story.
    renderTimeline([
      {
        day: "2026-06-03",
        heading: "Wednesday, June 3, 2026",
        news_events: [
          makeEvent({ summary: "Older story.", ...at("2026-06-03T08:00:00Z") }),
          makeEvent({ summary: "Newest story.", ...at("2026-06-03T20:00:00Z") }),
        ],
        tmdb_events: [makeEvent({ summary: "Midday TMDB.", ...at("2026-06-03T12:00:00Z") })],
      },
      makeDayGroup("2026-05-01", "Friday, May 1, 2026", [
        makeEvent({ summary: "Last month.", ...at("2026-05-01T12:00:00Z") }),
      ]),
    ]);
    await screen.findByText("Newest story.");
    expect(screen.getAllByRole("listitem").map((li) => li.querySelector("p")?.textContent)).toEqual(
      ["Newest story.", "Midday TMDB.", "Older story.", "Last month."],
    );
  });

  it("puts the later-published of two updates with the same time first", async () => {
    renderTimeline([
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [
          makeEvent({
            summary: "Published later.",
            occurred_at: "2026-06-01T00:00:00Z",
            created_at: "2026-06-05T00:00:00Z",
          }),
        ],
        tmdb_events: [
          makeEvent({
            summary: "Published first.",
            occurred_at: "2026-06-01T00:00:00Z",
            created_at: "2026-06-04T00:00:00Z",
          }),
        ],
      },
    ]);
    await screen.findByText("Published first.");
    expect(screen.getAllByRole("listitem").map((li) => li.querySelector("p")?.textContent)).toEqual(
      ["Published later.", "Published first."],
    );
  });

  it("has no heading in the section but its h2: no day, no group, no note", async () => {
    renderTimeline([
      {
        day: "2026-06-02",
        heading: "Tuesday, June 2, 2026",
        news_events: [makeEvent({ summary: "News.", ...at("2026-06-02T08:00:00Z") })],
        tmdb_events: [
          makeEvent({
            summary: "Date.",
            event_type: "release_date",
            ...at("2026-06-02T09:00:00Z"),
          }),
        ],
      },
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [
        makeEvent({ summary: "Older.", ...at("2026-06-01T08:00:00Z") }),
      ]),
    ]);
    await screen.findByText("Older.");
    expect(screen.getAllByRole("heading").map((h) => h.textContent)).toEqual(["Latest updates"]);
    expect(screen.queryByText(/Tuesday, June 2, 2026|Monday, June 1, 2026/)).toBeNull();
    expect(screen.queryByText("In the news")).toBeNull();
    expect(screen.queryByText("Film updates")).toBeNull();
  });

  it("dates each row, gives its source, and names no film", async () => {
    renderTimeline([
      {
        day: "2026-06-02",
        heading: "Tuesday, June 2, 2026",
        news_events: [
          makeEvent({
            summary: "Cast in the lead.",
            confidence: "rumored",
            ...at("2026-06-02T08:00:00Z"),
            sources: [
              { url: "https://v.test/a", source: "Variety", title: "A", published_at: null },
            ],
          }),
        ],
        tmdb_events: [
          makeEvent({
            summary: "Shooting has wrapped.",
            event_type: "production_wrap",
            confidence: "rumored",
            provenance: "catalog",
            ...at("2026-06-01T08:00:00Z"),
          }),
        ],
      },
    ]);
    const [news, tmdb] = await screen.findAllByRole("listitem");
    expect(news).toHaveTextContent("unconfirmedCast in the lead.Jun 2, 2026 · Variety");
    expect(within(news).getByRole("link", { name: "Variety" })).toBeInTheDocument();
    expect(tmdb).toHaveTextContent(/^Shooting has wrapped\.Jun 1, 2026 · From TMDB$/);
    expect(document.querySelectorAll("a[href^='/film/']")).toHaveLength(0);
  });

  it("explains the update groups from one info button after the count (NEU-3086, D-2)", async () => {
    renderTimeline([
      makeDayGroup("2026-06-02", "Tuesday, June 2, 2026", [makeEvent({ summary: "One." })]),
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [makeEvent({ summary: "Two." })]),
    ]);
    const heading = await screen.findByRole("heading", { level: 2, name: "Latest updates" });
    const buttons = screen.getAllByRole("button", { name: UPDATE_SOURCES_LABEL });
    expect(buttons).toHaveLength(1);
    expect(heading.parentElement).toContainElement(buttons[0]);
    expect(screen.getByText("(2)").nextElementSibling).toBe(buttons[0]);

    // No In the news heading here to name the first entry after (NEU-3085 D-10).
    await userEvent.click(buttons[0]);
    const panel = screen.getByRole("dialog", { name: UPDATE_SOURCES_TITLE });
    expect(
      within(panel)
        .getAllByRole("term")
        .map((t) => t.textContent),
    ).toEqual(["A linked outlet", "From TMDB", "Listed on TMDB, not verified"]);
  });

  it("prints no help paragraph (D-7)", async () => {
    renderTimeline([
      makeDayGroup("2026-06-02", "Tuesday, June 2, 2026", [makeEvent({ summary: "One." })]),
    ]);
    await screen.findByText("One.");
    expect(screen.queryByText(/lead with what the trades|no outlet has reported/i)).toBeNull();
  });
});

/** Nine updates over three days, as the API sends them: newest day first, each list oldest
 *  first, news and TMDB apart. In date order they are n1…n9, so the fold shows n1…n5. */
const NINE: FilmDayGroup[] = [
  {
    day: "2026-06-03",
    heading: "Wednesday, June 3, 2026",
    news_events: [
      makeEvent({ event_id: "n3", summary: "Update n3.", ...at("2026-06-03T08:00:00Z") }),
      makeEvent({ event_id: "n1", summary: "Update n1.", ...at("2026-06-03T20:00:00Z") }),
    ],
    tmdb_events: [
      makeEvent({ event_id: "n2", summary: "Update n2.", ...at("2026-06-03T09:00:00Z") }),
    ],
  },
  {
    day: "2026-06-02",
    heading: "Tuesday, June 2, 2026",
    news_events: [
      makeEvent({ event_id: "n7", summary: "Update n7.", ...at("2026-06-02T08:00:00Z") }),
      makeEvent({ event_id: "n5", summary: "Update n5.", ...at("2026-06-02T12:00:00Z") }),
    ],
    tmdb_events: [
      makeEvent({ event_id: "n6", summary: "Update n6.", ...at("2026-06-02T10:00:00Z") }),
      makeEvent({ event_id: "n4", summary: "Update n4.", ...at("2026-06-02T20:00:00Z") }),
    ],
  },
  {
    day: "2026-06-01",
    heading: "Monday, June 1, 2026",
    news_events: [
      makeEvent({ event_id: "n9", summary: "Update n9.", ...at("2026-06-01T08:00:00Z") }),
      makeEvent({ event_id: "n8", summary: "Update n8.", ...at("2026-06-01T20:00:00Z") }),
    ],
    tmdb_events: [],
  },
];

/** The summaries a reader can see, in page order. */
function visibleUpdates() {
  return screen
    .queryAllByText(/Update n\d\./)
    .filter((el) => el.closest("[hidden]") === null)
    .map((el) => el.textContent?.match(/Update n\d\./)?.[0]);
}

describe("EventTimeline fold", () => {
  afterEach(() => vi.restoreAllMocks());

  it("folds to the five newest updates in date order", async () => {
    renderTimeline(NINE);
    await waitFor(() =>
      expect(visibleUpdates()).toEqual([
        "Update n1.",
        "Update n2.",
        "Update n3.",
        "Update n4.",
        "Update n5.",
      ]),
    );
    expect(screen.getByRole("button", { name: "Show all 9" })).toBeInTheDocument();
  });

  it("opens every update in place", async () => {
    renderTimeline(NINE);
    await userEvent.click(await screen.findByRole("button", { name: "Show all 9" }));
    expect(visibleUpdates()).toHaveLength(9);
    expect(screen.getByRole("button", { name: "Show fewer" })).toBeInTheDocument();
  });

  it("does not fold seven updates", async () => {
    renderTimeline([NINE[0], NINE[1]]);
    await waitFor(() => expect(visibleUpdates()).toHaveLength(7));
    expect(screen.queryByRole("button", { name: /show all/i })).toBeNull();
  });

  it("opens the fold and lands on a folded update named in the URL on load (D-8)", async () => {
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    renderTimeline(NINE, "/#event-n9");
    await waitFor(() => expect(visibleUpdates()).toHaveLength(9));
    await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
    expect(scroll.mock.contexts[0]).toBe(document.getElementById("event-n9"));
  });

  it("opens the fold from a link on the page, and again after Show fewer", async () => {
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    renderTimeline(NINE, "/", "event-n8");
    const link = await screen.findByRole("link", { name: "Go to update" });

    await userEvent.click(link);
    await waitFor(() => expect(visibleUpdates()).toHaveLength(9));
    await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
    expect(scroll.mock.contexts[0]).toBe(document.getElementById("event-n8"));

    await userEvent.click(screen.getByRole("button", { name: "Show fewer" }));
    expect(visibleUpdates()).toHaveLength(5);

    // The same link, the same hash: still a navigation, so the fold opens again.
    await userEvent.click(link);
    await waitFor(() => expect(visibleUpdates()).toHaveLength(9));
    await waitFor(() => expect(scroll).toHaveBeenCalledTimes(2));
  });

  it.each([
    ["an update already shown", "/#event-n2"],
    ["an update not on the page", "/#event-gone"],
    ["an anchor that is not an update", "/#top"],
    ["a hash that is not valid percent-encoding", "/#%E0"],
  ])("leaves the fold alone for %s", async (_label, path) => {
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    renderTimeline(NINE, path);
    await screen.findByRole("button", { name: "Show all 9" });
    expect(visibleUpdates()).toHaveLength(5);
    expect(scroll).not.toHaveBeenCalled();
  });
});
