import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoutesStub } from "react-router";
import { http, HttpResponse } from "msw";
import { server } from "@/test/msw/server";
import { env } from "@/env";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import { followGraphHandlers } from "@/test/msw/follows";
import { AuthProvider } from "@/components/AuthContext";
import { FilmHeader } from "@/components/film/FilmHeader";
import { FOLLOW_CUE, LOCKED_COPY } from "@/components/follow/access";
import type { ArcStage, AuthedUser, FilmDetail, FilmEvent, Follow } from "@/api/types";
import { writeTimelineHint } from "@/lib/timeline-hint";
import { followsKey } from "@/api/query-keys";

const film: FilmDetail = {
  ref: "the-odyssey-2026",
  title: "The Odyssey",
  release_date: "2026-07-17",
  release_year: 2026,
  poster_path: "/poster.jpg",
  arc_stage: "shooting",
  day_groups: [],
  overview: null,
  tagline: null,
  runtime: 148,
  genres: ["Adventure", "Drama"],
  production_countries: [],
  vote_average: null,
  vote_count: null,
  original_language: "en",
  backdrop_path: null,
  production_companies: ["Universal Pictures"],
  collection: null,
  release_dates: [
    {
      country: "US",
      release_type: 3,
      type_label: "Theatrical (limited)",
      date: "2026-07-17T00:00:00Z",
      certification: "PG-13",
    },
  ],
  alternative_titles: [],
  cast: [],
  crew: [
    { name: "Christopher Nolan", job: "Director", department: "Directing" },
    { name: "Christopher Nolan", job: "Screenplay", department: "Writing" },
    { name: "Jonathan Nolan", job: "Story", department: "Writing" },
  ],
  tmdb_id: 603,
  imdb_id: "tt0133093",
};

describe("FilmHeader", () => {
  it("renders the title, parenthetical year, poster, and arc", () => {
    render(<FilmHeader film={film} />);
    expect(screen.getByRole("heading", { name: "The Odyssey" })).toHaveClass("name-heading");
    expect(screen.getByText("(2026)")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /the odyssey poster/i })).toHaveAttribute(
      "src",
      "https://image.tmdb.org/t/p/w342/poster.jpg",
    );
    expect(screen.getByLabelText("Production status")).toBeInTheDocument();
  });

  it("renders Director / Screenplay / Story as separate labels from crew", () => {
    render(<FilmHeader film={film} />);
    expect(screen.getByText("Director")).toBeInTheDocument();
    expect(screen.getByText("Screenplay")).toBeInTheDocument();
    expect(screen.getByText("Story")).toBeInTheDocument();
    // Director name appears (Christopher Nolan is both Director and Screenplay → listed in each)
    expect(screen.getAllByText("Christopher Nolan").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Jonathan Nolan")).toBeInTheDocument();
  });

  it("omits a billing label with no people (no Writer credit here)", () => {
    render(<FilmHeader film={film} />);
    expect(screen.queryByText("Writer")).not.toBeInTheDocument();
  });

  it("keeps the record out of the header: the Details section holds it (D-4)", () => {
    render(<FilmHeader film={{ ...film, production_countries: ["USA"] }} />);
    for (const label of ["Runtime", "Rating", "Genres", "Country", "Universal Pictures"]) {
      expect(screen.queryByText(label)).toBeNull();
    }
    expect(screen.queryByRole("link", { name: /imdb/i })).toBeNull();
    expect(screen.queryByRole("link", { name: /^tmdb$/i })).toBeNull();
  });

  it("omits the poster when none is set", () => {
    render(<FilmHeader film={{ ...film, poster_path: null }} />);
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("omits the parenthetical entirely when the film is undated", () => {
    // No arc-stage fallback here: the ArcStepper directly below already states production
    // status, so "(In development)" beside the title is duplication (NEU-1215). Assert absence,
    // not an empty string — an empty "()" is the failure this guards against.
    render(<FilmHeader film={{ ...film, release_year: null, arc_stage: "in_development" }} />);
    expect(screen.queryByText("(2026)")).toBeNull();
    expect(screen.queryByText("(In development)")).toBeNull();
    expect(screen.queryByText("()")).toBeNull();
  });

  it("shows a Canceled banner in place of the steps for a canceled film", () => {
    // A canceled film is not at any step (UX-8, NEU-3063): the banner replaces the stepper.
    render(<FilmHeader film={{ ...film, arc_stage: "canceled" }} />);
    // Twice: the status line under the title, and the banner beside the poster.
    expect(screen.getAllByText("Canceled")).toHaveLength(2);
    expect(screen.queryByLabelText("Production status")).toBeNull();
    expect(document.querySelector('[aria-current="step"]')).toBeNull();
    for (const label of ["In development", "Shooting", "Wrapped", "Released"]) {
      expect(screen.queryByText(label)).toBeNull();
    }
  });

  it.each([
    [
      "the stage and the date",
      "wrapped",
      { date: "2027-02-05", place: null },
      "Wrapped · Opens Feb 5, 2027",
    ],
    [
      "the date and the place",
      "wrapped",
      { date: "2027-03-10", place: "France" },
      "Wrapped · Opens Mar 10, 2027 in France",
    ],
    ["the stage alone with no opening", "shooting", null, "Shooting"],
    ["the stage alone with the opening missing", "shooting", undefined, "Shooting"],
    [
      "Canceled alone, whatever the opening",
      "canceled",
      { date: "2027-02-05", place: null },
      "Canceled",
    ],
  ] as const)(
    "puts %s on the status line under the title (D-1)",
    (_label, stage, opening, line) => {
      render(<FilmHeader film={{ ...film, arc_stage: stage, opening }} />);
      const title = screen.getByRole("heading", { level: 1 }).parentElement!;
      expect(title.nextElementSibling).toHaveTextContent(new RegExp(`^${line}$`));
    },
  );

  it("words an unknown stage as the first step on the status line", () => {
    render(<FilmHeader film={{ ...film, arc_stage: "in_limbo" as ArcStage }} />);
    const title = screen.getByRole("heading", { level: 1 }).parentElement!;
    expect(title.nextElementSibling).toHaveTextContent(/^In development$/);
  });

  it("renders a stage this build does not know without failing", () => {
    // The API can deploy ahead of the Worker (UX-6): an unknown stage draws the steps with
    // the first one current, as its label reads it (NEU-3083), rather than throwing.
    render(<FilmHeader film={{ ...film, arc_stage: "in_limbo" as ArcStage }} />);
    expect(screen.getByLabelText("Production status")).toBeInTheDocument();
    expect(document.querySelector('[aria-current="step"]')?.textContent).toBe("In development");
  });

  it("keeps the year and omits the arc-stage label for a dated film", () => {
    render(<FilmHeader film={film} />);
    expect(screen.getByText("(2026)")).toBeInTheDocument();
    expect(screen.queryByText("(Shooting)")).toBeNull();
  });

  it("links the billing rows to their person pages (EF-16)", () => {
    // The most prominent person names on the page, and the ones that stayed plain text when
    // NEU-1419 linked the cast and crew *lists*. With the row buttons gone the link is the
    // only way to reach a director from here, so an unlinked one is a person the reader
    // cannot follow at all.
    const Stub = createRoutesStub([
      {
        path: "/film/:ref",
        Component: () => (
          <FilmHeader
            film={{
              ...film,
              crew: [
                {
                  name: "Christopher Nolan",
                  job: "Director",
                  department: "Directing",
                  person_id: 525,
                },
                { name: "Jonathan Nolan", job: "Story", department: "Writing", person_id: 527 },
              ],
            }}
          />
        ),
      },
    ]);
    render(<Stub initialEntries={["/film/the-odyssey-2026"]} />);

    expect(screen.getByRole("link", { name: "Christopher Nolan" })).toHaveAttribute(
      "href",
      "/person/525-christopher-nolan",
    );
    // A Story credit is linked too. It never carried a follow button, on D-11's seed grade,
    // which is exactly the gap the link closes.
    expect(screen.getByRole("link", { name: "Jonathan Nolan" })).toHaveAttribute(
      "href",
      "/person/527-jonathan-nolan",
    );
  });

  it("leaves a billing name the payload cannot identify as plain text", () => {
    // The default fixture's crew carries no `person_id` — today's every case for the public
    // film DTO — and a link here would point at `/person/undefined`.
    render(<FilmHeader film={film} />);
    expect(screen.queryByRole("link", { name: "Christopher Nolan" })).not.toBeInTheDocument();
    expect(screen.getAllByText("Christopher Nolan").length).toBeGreaterThan(0);
  });

  it("links TMDB's watch page beside the other buttons once the film is out (D-2)", () => {
    const { rerender } = render(<FilmHeader film={film} />);
    expect(screen.queryByRole("link", { name: /where to watch/i })).toBeNull();
    rerender(<FilmHeader film={film} watchable />);
    const watch = screen.getByRole("link", { name: "Where to watch (TMDB)" });
    expect(watch).toHaveAttribute("href", "https://www.themoviedb.org/movie/603/watch?locale=US");
    expect(watch).toHaveAttribute("target", "_blank");
    expect(watch).toHaveAttribute("rel", "noopener noreferrer");
    // It hosts no provider data, so it credits nobody.
    expect(screen.queryByText(/JustWatch/)).toBeNull();
  });

  it("leaves no row of buttons when none applies", () => {
    // No film id, no trailer, not out: nothing to follow, play or watch.
    const { container } = render(<FilmHeader film={film} />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    expect(container.querySelector("header")?.children).toHaveLength(3);
  });
});

describe("FilmHeader follow affordances", () => {
  const FILM_ID = "11111111-1111-4111-8111-111111111111";

  const trailerDay = {
    day: "2026-06-30",
    heading: "Tuesday, June 30, 2026",
    news_events: [],
    tmdb_events: [
      {
        event_id: "evt-trailer",
        event_type: "trailer",
        confidence: "confirmed",
        created_at: "2026-06-30T00:00:00Z",
        occurred_at: "2026-06-30T00:00:00Z",
        summary: "A trailer is out.",
        summary_edited: false,
        status: "published",
        superseded_by: null,
        provenance: "catalog",
        video_key: "abc123",
        sources: [],
      } satisfies FilmEvent,
    ],
  };

  function renderHeader(overrides: Partial<FilmDetail> = {}, { watchable = false } = {}) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      {
        path: "/film/:ref",
        Component: () => <FilmHeader film={{ ...film, ...overrides }} watchable={watchable} />,
      },
    ]);
    const result = render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/film/the-odyssey-2026"]} />
        </AuthProvider>
      </QueryClientProvider>,
    );
    return { ...result, qc };
  }

  it("offers exactly one follow button on the whole header (EF-16)", async () => {
    // The count is the assertion. The header used to carry the film's button *and* the
    // franchise's, and the cast, crew and company rows carried more below it; a reader
    // deciding whether to follow a film had four kinds of button to tell apart. One here,
    // and the entity pages hold the rest.
    server.use(meHandler({ entitled: true }), ...followGraphHandlers().handlers);
    renderHeader({ id: FILM_ID, collection: { name: "The Odyssey Collection", id: 726871 } });

    expect(
      await screen.findByRole("button", { name: /^follow the odyssey$/i }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /follow/i })).toHaveLength(1);
  });

  it("follows the film by its UUID, not its TMDB id", async () => {
    // A title follow keyed on anything else would never match its own row in
    // `["me","follows"]`, so the button would read "Follow" forever.
    const graph = followGraphHandlers();
    server.use(meHandler({ entitled: true }), ...graph.handlers);
    renderHeader({ id: FILM_ID });

    await userEvent.click(await screen.findByRole("button", { name: /^follow the odyssey$/i }));

    await waitFor(() =>
      expect(graph.follows).toEqual([
        expect.objectContaining({ entity_type: "title", entity_id: FILM_ID }),
      ]),
    );
  });

  it("says what following a film does, as text rather than a tooltip", async () => {
    server.use(meHandler({ entitled: true }), ...followGraphHandlers().handlers);
    renderHeader({ id: FILM_ID });

    await screen.findByRole("button", { name: /^follow the odyssey$/i });
    expect((await screen.findByText(FOLLOW_CUE)).tagName).toBe("P");
  });

  it("reads the cue to an anonymous visitor too — they are who needs it", async () => {
    server.use(unauthMeHandler());
    renderHeader({ id: FILM_ID });

    expect(
      await screen.findByRole("link", { name: /sign in to follow the odyssey/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(FOLLOW_CUE)).toBeInTheDocument();
  });

  it("keeps the locked tooltip and the cue apart in the locked state", async () => {
    // The two pieces of copy share this row and must not fight: the locked explanation stays
    // a native `title` on the disabled button's wrapper, the cue stays ordinary text below.
    server.use(meHandler({ entitled: false }));
    renderHeader({ id: FILM_ID });

    const button = await screen.findByRole("button", { name: /^follow the odyssey$/i });
    expect(button).toBeDisabled();
    expect(button.parentElement).toHaveAttribute("title", LOCKED_COPY);
    expect(screen.getByText(FOLLOW_CUE)).toBeInTheDocument();
  });

  it("offers neither control nor cue while the payload carries no film id", () => {
    // A cue explaining a button that is not there would be worse than silence.
    renderHeader();
    expect(screen.queryByRole("button", { name: /follow the odyssey/i })).not.toBeInTheDocument();
    expect(screen.queryByText(FOLLOW_CUE)).not.toBeInTheDocument();
  });

  it("puts Follow, Trailer and Where to watch in one row, with the cue under it", async () => {
    server.use(meHandler({ entitled: true }), ...followGraphHandlers().handlers);
    renderHeader({ id: FILM_ID, day_groups: [trailerDay] }, { watchable: true });

    const follow = await screen.findByRole("button", { name: /^follow the odyssey$/i });
    await screen.findByText(FOLLOW_CUE);
    const row = screen.getByRole("button", { name: "Trailer" }).parentElement!;
    expect(row).toContainElement(follow);
    expect(row).toContainElement(screen.getByRole("link", { name: "Where to watch (TMDB)" }));
    expect(row.nextElementSibling).toHaveTextContent(FOLLOW_CUE);
  });

  it("opens the trailer under the row, above the cue", async () => {
    server.use(meHandler({ entitled: true }), ...followGraphHandlers().handlers);
    renderHeader({ id: FILM_ID, day_groups: [trailerDay] });

    await screen.findByRole("button", { name: /^follow the odyssey$/i });
    await screen.findByText(FOLLOW_CUE);
    const button = screen.getByRole("button", { name: "Trailer" });
    await userEvent.click(button);
    const player = document.querySelector("iframe")!.parentElement!.parentElement!;
    expect(button.parentElement!.nextElementSibling).toBe(player);
    expect(player.nextElementSibling).toHaveTextContent(FOLLOW_CUE);
  });

  it("shows no cue with the Trailer button alone", () => {
    renderHeader({ day_groups: [trailerDay] });
    expect(screen.getByRole("button", { name: "Trailer" })).toBeInTheDocument();
    expect(screen.queryByText(FOLLOW_CUE)).toBeNull();
  });

  /** The follow cue is for people who follow nothing (NEU-3086, D-7), by what they follow now. */
  describe("the follow cue (NEU-3086, D-7)", () => {
    const someFollow: Follow = {
      entity_type: "person",
      entity_id: "525",
      name: "Christopher Nolan",
      image_path: null,
      source: "manual",
      headline_release: null,
      created_at: "2026-01-01T00:00:00Z",
      last_activity_at: null,
    };

    /** Waits until the follow list has settled as `status`, then lets the render it schedules
     *  run, so an absent cue is the settled answer and not the one before the list landed. */
    async function followListSettled(qc: QueryClient, status: "success" | "error") {
      await waitFor(() => expect(qc.getQueryState(followsKey)?.status).toBe(status));
      await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
    }

    /** A response the test releases, so "before it answers" is a state the test holds. */
    function held<T>() {
      let release!: (value: T) => void;
      const promise = new Promise<T>((resolve) => (release = resolve));
      return { promise, release };
    }

    it("is hidden from a reader who follows anything, of any kind", async () => {
      server.use(
        meHandler({ entitled: true }),
        ...followGraphHandlers({ follows: [someFollow] }).handlers,
      );
      const { qc } = renderHeader({ id: FILM_ID });

      await screen.findByRole("button", { name: /^follow the odyssey$/i });
      await followListSettled(qc, "success");
      expect(screen.queryByText(FOLLOW_CUE)).toBeNull();
    });

    it("is hidden while the follow list loads, then shown when it comes back empty", async () => {
      const list = held<void>();
      server.use(
        meHandler({ entitled: true }),
        http.get(`${env.apiBaseUrl}/me/follows`, async () => {
          await list.promise;
          return HttpResponse.json({ items: [] });
        }),
      );
      renderHeader({ id: FILM_ID });

      await screen.findByRole("button", { name: /^follow the odyssey$/i });
      expect(screen.queryByText(FOLLOW_CUE)).toBeNull();
      list.release();
      expect(await screen.findByText(FOLLOW_CUE)).toBeInTheDocument();
    });

    it("is hidden when the follow list cannot be read", async () => {
      server.use(
        meHandler({ entitled: true }),
        http.get(`${env.apiBaseUrl}/me/follows`, () =>
          HttpResponse.json({ detail: "boom" }, { status: 500 }),
        ),
      );
      const { qc } = renderHeader({ id: FILM_ID });

      await screen.findByRole("button", { name: /^follow the odyssey$/i });
      await followListSettled(qc, "error");
      expect(screen.queryByText(FOLLOW_CUE)).toBeNull();
    });

    it("goes on a first follow and comes back on the last unfollow", async () => {
      server.use(meHandler({ entitled: true }), ...followGraphHandlers().handlers);
      renderHeader({ id: FILM_ID });

      const follow = await screen.findByRole("button", { name: /^follow the odyssey$/i });
      expect(await screen.findByText(FOLLOW_CUE)).toBeInTheDocument();
      await userEvent.click(follow);
      await waitFor(() => expect(screen.queryByText(FOLLOW_CUE)).toBeNull());

      await userEvent.click(await screen.findByRole("button", { name: /^unfollow the odyssey$/i }));
      expect(await screen.findByText(FOLLOW_CUE)).toBeInTheDocument();
    });

    it("is hidden while the timeline hint predicts a reader with access", async () => {
      writeTimelineHint({ entitled: true } as AuthedUser);
      const me = held<void>();
      try {
        server.use(
          http.get(`${env.apiBaseUrl}/me`, async () => {
            await me.promise;
            return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
          }),
        );
        renderHeader({ id: FILM_ID });

        // `hinted`: the button still reads as signed out, and the cue waits.
        expect(
          screen.getByRole("link", { name: /sign in to follow the odyssey/i }),
        ).toBeInTheDocument();
        expect(screen.queryByText(FOLLOW_CUE)).toBeNull();
        // The account answers signed out, so the reader is anonymous and the cue appears.
        me.release();
        expect(await screen.findByText(FOLLOW_CUE)).toBeInTheDocument();
      } finally {
        writeTimelineHint(null);
      }
    });
  });
});

describe("FilmHeader trailer button", () => {
  function trailer(overrides: Partial<FilmEvent> = {}): FilmEvent {
    return {
      event_id: "evt-trailer",
      event_type: "trailer",
      confidence: "confirmed",
      created_at: "2026-06-30T00:00:00Z",
      occurred_at: "2026-06-30T00:00:00Z",
      summary: "A trailer is out.",
      summary_edited: false,
      status: "published",
      superseded_by: null,
      provenance: "catalog",
      video_key: "abc123",
      sources: [],
      ...overrides,
    };
  }

  function withEvents(events: FilmEvent[]): FilmDetail {
    return {
      ...film,
      day_groups: [
        {
          day: "2026-06-30",
          heading: "Tuesday, June 30, 2026",
          news_events: [],
          tmdb_events: events,
        },
      ],
    };
  }

  // D-35 promotes the newest trailer out of the timeline; the player itself is the same
  // privacy-enhanced embed the cards use (NEU-1386).
  it("promotes the newest trailer on the page into a header button", async () => {
    render(<FilmHeader film={withEvents([trailer()])} />);
    await userEvent.click(screen.getByRole("button", { name: "Trailer" }));
    const frame = document.querySelector("iframe");
    expect(frame).toHaveAttribute("src", "https://www.youtube-nocookie.com/embed/abc123");
    expect(frame).toHaveAttribute("title", "The Odyssey trailer");
  });

  it("offers no button when the page holds no playable trailer", () => {
    render(<FilmHeader film={withEvents([trailer({ video_key: null })])} />);
    expect(screen.queryByRole("button", { name: "Trailer" })).toBeNull();
  });

  it("offers no button on a film with no events at all", () => {
    render(<FilmHeader film={film} />);
    expect(screen.queryByRole("button", { name: "Trailer" })).toBeNull();
  });
});
