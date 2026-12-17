import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Link, RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/components/AuthContext";
import { EventTimeline } from "@/components/film/EventTimeline";
import { SECTION_SPLIT_EXPLAINER } from "@/components/film/labels";
import type { FilmDayGroup, FilmEvent } from "@/api/types";

function makeEvent(overrides: Partial<FilmEvent>): FilmEvent {
  return {
    event_id: "evt-default",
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

  it("groups events by day, newest day first", async () => {
    renderTimeline([
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [
        makeEvent({
          summary: "Trailer dropped.",
          event_type: "trailer",
          created_at: "2026-06-01T00:00:00Z",
          occurred_at: "2026-06-01T00:00:00Z",
        }),
      ]),
      makeDayGroup("2025-01-01", "Wednesday, January 1, 2025", [
        makeEvent({ summary: "Casting announced.", created_at: "2025-01-01T00:00:00Z" }),
      ]),
    ]);
    await waitFor(() => {
      const summaries = screen.getAllByText(/announced|dropped/);
      expect(summaries[0].textContent).toContain("Trailer dropped.");
      expect(summaries[1].textContent).toContain("Casting announced.");
    });
  });

  it("renders a day heading for each day", async () => {
    renderTimeline([
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [
        makeEvent({
          summary: "Trailer dropped.",
          event_type: "trailer",
          created_at: "2026-06-01T00:00:00Z",
          occurred_at: "2026-06-01T00:00:00Z",
        }),
      ]),
      makeDayGroup("2025-01-01", "Wednesday, January 1, 2025", [
        makeEvent({ summary: "Casting announced.", created_at: "2025-01-01T00:00:00Z" }),
      ]),
    ]);
    expect(await screen.findByText(/June 1, 2026/)).toBeInTheDocument();
    expect(screen.getByText(/January 1, 2025/)).toBeInTheDocument();
  });

  it("orders events within a day newest-first", async () => {
    renderTimeline([
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [
        makeEvent({ summary: "Earlier today.", created_at: "2026-06-01T08:00:00Z" }),
        makeEvent({ summary: "Later today.", created_at: "2026-06-01T20:00:00Z" }),
      ]),
    ]);
    await waitFor(() => {
      // The API sends a day's updates oldest first; the page reverses them, so a day reads
      // newest first as the days do (NEU-3071 D-7).
      const summaries = screen.getAllByText(/today/);
      expect(summaries[0].textContent).toContain("Later today.");
      expect(summaries[1].textContent).toContain("Earlier today.");
    });
  });

  it("renders news and tmdb sections when both present", async () => {
    renderTimeline([
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [makeEvent({ summary: "News event.", created_at: "2026-06-01T08:00:00Z" })],
        tmdb_events: [makeEvent({ summary: "TMDB event.", created_at: "2026-06-01T12:00:00Z" })],
      },
    ]);
    expect(await screen.findByText(/In the news/i)).toBeInTheDocument();
    expect(screen.getByText("Not yet reported")).toBeInTheDocument();
    expect(screen.getByText(/TMDB event/)).toBeInTheDocument();
  });

  it("renders tmdb events inline without collapse on a tmdb-only day", async () => {
    renderTimeline([
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [],
        tmdb_events: [
          makeEvent({ summary: "Only TMDB event.", created_at: "2026-06-01T12:00:00Z" }),
        ],
      },
    ]);
    expect(await screen.findByText(/Only TMDB event/)).toBeInTheDocument();
    expect(screen.getByText("Not yet reported")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /not yet reported/i })).not.toBeInTheDocument();
  });

  it("heads Not yet reported with the bare name and badges only In the news", async () => {
    // Per-event badges under Not yet reported read as an unexplained mix, and the heading makes
    // no certainty claim, since many of its events are confirmed (NEU-3065). In the news keeps
    // its badges.
    renderTimeline([
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [
          makeEvent({
            summary: "Rumored casting.",
            confidence: "rumored",
            created_at: "2026-06-01T08:00:00Z",
          }),
        ],
        tmdb_events: [
          makeEvent({
            summary: "Release date set.",
            event_type: "release_date",
            // Rumored, so a badge would show if the section allowed one (NEU-3074).
            confidence: "rumored",
            provenance: "catalog",
            created_at: "2026-06-01T12:00:00Z",
          }),
        ],
      },
    ]);
    const tmdbHeading = await screen.findByRole("heading", {
      level: 4,
      name: "Not yet reported",
    });
    const tmdbSection = tmdbHeading.parentElement!;
    expect(within(tmdbSection).queryByText("unconfirmed")).toBeNull();
    const newsSection = screen.getByText("In the news").parentElement!;
    expect(within(newsSection).getByText("unconfirmed")).toBeInTheDocument();
    // Same type on both sides: the heading and the order are the whole demotion (NEU-1467).
    expect(screen.getByText("Release date set.", { exact: false }).className).toBe(
      screen.getByText("Rumored casting.", { exact: false }).className,
    );
  });

  it("renders no In the news heading on a TMDB-only day and no Not yet reported heading on a news-only day", async () => {
    renderTimeline([
      {
        day: "2026-06-02",
        heading: "Tuesday, June 2, 2026",
        news_events: [],
        tmdb_events: [makeEvent({ summary: "Catalog only.", created_at: "2026-06-02T12:00:00Z" })],
      },
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [makeEvent({ summary: "News only.", created_at: "2026-06-01T08:00:00Z" })],
        tmdb_events: [],
      },
    ]);
    await screen.findByText(/Catalog only/);
    expect(screen.getAllByText("In the news")).toHaveLength(1);
    expect(screen.getAllByText("Not yet reported")).toHaveLength(1);
    expect(screen.queryByText("None today")).toBeNull();
  });

  it("explains the section split once, above the day groups", async () => {
    renderTimeline([
      makeDayGroup("2026-06-02", "Tuesday, June 2, 2026", [makeEvent({ summary: "One." })]),
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [makeEvent({ summary: "Two." })]),
    ]);
    expect(await screen.findAllByText(SECTION_SPLIT_EXPLAINER)).toHaveLength(1);
  });

  it("renders both subgroups visible on initial render", async () => {
    renderTimeline([
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [makeEvent({ summary: "News event.", created_at: "2026-06-01T08:00:00Z" })],
        tmdb_events: [makeEvent({ summary: "TMDB event.", created_at: "2026-06-01T12:00:00Z" })],
      },
    ]);
    expect(await screen.findByText(/News event/)).toBeInTheDocument();
    expect(screen.getByText(/TMDB event/)).toBeInTheDocument();
    expect(screen.getByText(/In the news/i)).toBeInTheDocument();
    expect(screen.getByText("Not yet reported")).toBeInTheDocument();
  });

  it("hands each card its day, so only a backdated beat discloses first seen", async () => {
    renderTimeline([
      {
        day: "2026-06-01",
        heading: "Monday, June 1, 2026",
        news_events: [
          makeEvent({ summary: "Same-day beat.", occurred_at: "2026-06-01T08:00:00Z" }),
        ],
        tmdb_events: [
          makeEvent({ summary: "Backdated beat.", occurred_at: "2026-05-25T12:00:00Z" }),
        ],
      },
    ]);
    await screen.findByText(/Backdated beat/);
    const lines = screen.getAllByText(/first seen/);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toHaveTextContent("first seen May 25, 2026");
  });

  it("renders section label even when only one subgroup is present", async () => {
    renderTimeline([
      makeDayGroup("2026-06-01", "Monday, June 1, 2026", [
        makeEvent({ summary: "Only news event.", created_at: "2026-06-01T08:00:00Z" }),
      ]),
    ]);
    expect(await screen.findByText(/Only news event/)).toBeInTheDocument();
    expect(screen.getByText(/In the news/i)).toBeInTheDocument();
  });
});

/** Nine updates over three days, the newest day first as the API sends the days, each day's
 *  updates oldest first as it sends them: page order is n1…n9, and the fold shows n1…n5. The
 *  last day is all folded. */
const NINE: FilmDayGroup[] = [
  {
    day: "2026-06-03",
    heading: "Wednesday, June 3, 2026",
    news_events: [
      makeEvent({ event_id: "n2", summary: "Update n2.", created_at: "2026-06-03T08:00:00Z" }),
      makeEvent({ event_id: "n1", summary: "Update n1.", created_at: "2026-06-03T20:00:00Z" }),
    ],
    tmdb_events: [
      makeEvent({ event_id: "n3", summary: "Update n3.", created_at: "2026-06-03T09:00:00Z" }),
    ],
  },
  {
    day: "2026-06-02",
    heading: "Tuesday, June 2, 2026",
    news_events: [
      makeEvent({ event_id: "n5", summary: "Update n5.", created_at: "2026-06-02T08:00:00Z" }),
      makeEvent({ event_id: "n4", summary: "Update n4.", created_at: "2026-06-02T20:00:00Z" }),
    ],
    tmdb_events: [
      makeEvent({ event_id: "n7", summary: "Update n7.", created_at: "2026-06-02T08:00:00Z" }),
      makeEvent({ event_id: "n6", summary: "Update n6.", created_at: "2026-06-02T20:00:00Z" }),
    ],
  },
  {
    day: "2026-06-01",
    heading: "Monday, June 1, 2026",
    news_events: [
      makeEvent({ event_id: "n9", summary: "Update n9.", created_at: "2026-06-01T08:00:00Z" }),
      makeEvent({ event_id: "n8", summary: "Update n8.", created_at: "2026-06-01T20:00:00Z" }),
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

  it("folds to the five newest updates, counting updates rather than days", async () => {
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

  it("hides a day heading and a section bar whose updates are all folded", async () => {
    renderTimeline(NINE);
    await screen.findByRole("button", { name: "Show all 9" });
    expect(screen.getByText("Monday, June 1, 2026").closest("[hidden]")).not.toBeNull();
    // June 2 keeps its In the news half and folds its Not yet reported half.
    expect(screen.getByText("Tuesday, June 2, 2026").closest("[hidden]")).toBeNull();
    const bars = screen.getAllByText("Not yet reported", { selector: "h4" });
    expect(bars.map((bar) => bar.closest("[hidden]") === null)).toEqual([true, false]);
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
