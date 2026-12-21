import { RouterContextProvider, createRoutesStub } from "react-router";
import { render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { cloudflareContext, type AppEnv } from "@/lib/load-context";
import FilmPage, { ErrorBoundary, loader, meta } from "@/routes/film";
import type { FilmDetail } from "@/api/types";

const BACKEND = "https://api.upmovies.localhost";

/** Overrides for one `callLoader` call: Worker env extras and inbound request headers. */
type LoaderCall = { env?: Partial<AppEnv>; headers?: Record<string, string> };

const film: FilmDetail = {
  ref: "12345-the-odyssey",
  title: "The Odyssey",
  release_date: "2026-07-17",
  release_year: 2026,
  poster_path: "/poster.jpg",
  arc_stage: "wrapped",
  day_groups: [
    {
      day: "2026-06-01",
      heading: "Monday, June 1, 2026",
      news_events: [
        {
          event_id: "evt-2",
          event_type: "trailer",
          confidence: "rumored",
          created_at: "2026-06-01T00:00:00Z",
          occurred_at: "2026-06-01T00:00:00Z",
          summary: "Trailer dropped.",
          summary_edited: false,
          status: "published",
          superseded_by: null,
          video_key: null,
          provenance: "story",
          sources: [],
        },
      ],
      tmdb_events: [],
    },
    {
      day: "2025-01-01",
      heading: "Wednesday, January 1, 2025",
      news_events: [
        {
          event_id: "evt-1",
          event_type: "casting",
          confidence: "confirmed",
          created_at: "2025-01-01T00:00:00Z",
          occurred_at: "2025-01-01T00:00:00Z",
          summary: "Casting announced.",
          summary_edited: false,
          status: "published",
          superseded_by: null,
          video_key: null,
          provenance: "story",
          sources: [
            {
              url: "https://deadline.com/a",
              source: "Deadline",
              title: "Cast",
              published_at: null,
            },
          ],
        },
      ],
      tmdb_events: [],
    },
  ],
  overview: "A contemporary retelling of Homer's epic voyage.",
  tagline: "The journey home begins.",
  runtime: 148,
  genres: ["Adventure", "Drama"],
  production_countries: [],
  vote_average: 7.8,
  vote_count: 1200,
  original_language: "en",
  backdrop_path: "/backdrop.jpg",
  production_companies: ["Universal Pictures"],
  collection: null,
  release_dates: [],
  alternative_titles: ["Odysseia", "Οδύσσεια"],
  cast: [
    { name: "Timothée Chalamet", character: "Telemachus", profile_path: "/tchalamet.jpg" },
    { name: "Cate Blanchett", character: null, profile_path: null },
  ],
  crew: [{ name: "Christopher Nolan", job: "Director", department: "Directing" }],
  tmdb_id: 603,
  imdb_id: "tt0133093",
};

function contextWithEnv(env: Partial<AppEnv> = {}) {
  const context = new RouterContextProvider();
  context.set(cloudflareContext, { env: { API_BASE_URL: BACKEND, ...env } });
  return context;
}

function callLoader(ref: string, search = "", { env, headers }: LoaderCall = {}) {
  return loader({
    request: new Request(`https://upmovies.example/film/${ref}${search}`, { headers }),
    context: contextWithEnv(env),
    params: { ref },
  } as unknown as Parameters<typeof loader>[0]);
}

describe("film route loader", () => {
  it("signs the fetch and forwards the visitor IP when the secret is set", async () => {
    let captured: Headers | undefined;
    server.use(
      http.get(`${BACKEND}/films/12345-the-odyssey`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json(film);
      }),
    );
    await callLoader("12345-the-odyssey", "", {
      env: { SSR_ORIGIN_SECRET: "s3cret" },
      headers: { "CF-Connecting-IP": "203.0.113.7" },
    });
    expect(captured?.get("X-Backlotter-Origin")).toBe("s3cret");
    expect(captured?.get("X-Backlotter-Client-IP")).toBe("203.0.113.7");
  });

  it("sends no signing headers when the secret is unset", async () => {
    let captured: Headers | undefined;
    server.use(
      http.get(`${BACKEND}/films/12345-the-odyssey`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json(film);
      }),
    );
    await callLoader("12345-the-odyssey", "", { headers: { "CF-Connecting-IP": "203.0.113.7" } });
    expect(captured?.get("X-Backlotter-Origin")).toBeNull();
    expect(captured?.get("X-Backlotter-Client-IP")).toBeNull();
  });

  it("fetches the film detail by ref", async () => {
    server.use(http.get(`${BACKEND}/films/12345-the-odyssey`, () => HttpResponse.json(film)));
    const data = await callLoader("12345-the-odyssey");
    expect(data.film.ref).toBe("12345-the-odyssey");
  });

  it("marks a film watchable once a US displayable date has passed (D-1542.8)", async () => {
    const released: FilmDetail = {
      ...film,
      release_dates: [
        {
          country: "US",
          release_type: 3,
          type_label: "Wide",
          date: "2020-06-25T00:00:00Z",
          certification: null,
        },
      ],
    };
    server.use(http.get(`${BACKEND}/films/12345-the-odyssey`, () => HttpResponse.json(released)));
    expect((await callLoader("12345-the-odyssey")).watchable).toBe(true);
  });

  it("does not mark an unreleased film watchable", async () => {
    const upcoming: FilmDetail = {
      ...film,
      release_dates: [
        {
          country: "US",
          release_type: 3,
          type_label: "Wide",
          date: "2099-06-25T00:00:00Z",
          certification: null,
        },
      ],
    };
    server.use(http.get(`${BACKEND}/films/12345-the-odyssey`, () => HttpResponse.json(upcoming)));
    expect((await callLoader("12345-the-odyssey")).watchable).toBe(false);
  });

  it("throws a 404 Response for an unknown ref", async () => {
    server.use(http.get(`${BACKEND}/films/missing`, () => new HttpResponse(null, { status: 404 })));
    await expect(callLoader("missing")).rejects.toMatchObject({ status: 404 });
  });

  // NEU-2284: Traefik answers for the API when it is out of rotation. The visitor gets the busy
  // page, the same 503 an overload gives, rather than the error page.
  it.each([
    ["a proxy's 503", () => new HttpResponse("no available server", { status: 503 })],
    ["a 502", () => new HttpResponse("Bad Gateway", { status: 502 })],
    ["a 504", () => new HttpResponse("Gateway Timeout", { status: 504 })],
  ])("throws the busy 503 with Retry-After for %s", async (_label, respond) => {
    server.use(http.get(`${BACKEND}/films/12345-the-odyssey`, respond));
    const thrown = await callLoader("12345-the-odyssey").catch((e: unknown) => e);
    expect(thrown).toMatchObject({ type: "DataWithResponseInit" });
    const { init } = thrown as { init: ResponseInit };
    expect(init.status).toBe(503);
    expect(new Headers(init.headers).get("Retry-After")).toBe("5");
  });

  // NEU-2322: the API rate-limited this visitor. The document goes out as a 429 carrying the
  // API's wait, so a crawler backs off, rather than a 500 that says the site is broken.
  it.each([
    [
      "the API's 429",
      () =>
        HttpResponse.json(
          { detail: "rate_limited", bucket: "public", retry_after: 7 },
          { status: 429, headers: { "Retry-After": "7" } },
        ),
      "7",
    ],
    ["a 429 with a non-JSON body", () => new HttpResponse("slow down", { status: 429 }), "5"],
  ])("throws a 429 with Retry-After for %s", async (_label, respond, retryAfter) => {
    server.use(http.get(`${BACKEND}/films/12345-the-odyssey`, respond));
    const thrown = await callLoader("12345-the-odyssey").catch((e: unknown) => e);
    expect(thrown).toMatchObject({ type: "DataWithResponseInit" });
    const { init } = thrown as { init: ResponseInit };
    expect(init.status).toBe(429);
    expect(new Headers(init.headers).get("Retry-After")).toBe(retryAfter);
  });

  // NEU-1143: a ref resolves on its leading id, so several URLs reach the same film. Each is
  // sent to the canonical one, permanently — the old URLs are indexed, and only a 301 moves the
  // ranking signal onto the URL we now emit.
  it.each([
    ["a legacy slug URL", "the-odyssey-2026"],
    ["a bare id", "12345"],
    ["a stale decorative half", "12345-untitled-odyssey-project"],
  ])("301s %s to the canonical ref", async (_label, requested) => {
    server.use(http.get(`${BACKEND}/films/${requested}`, () => HttpResponse.json(film)));

    const thrown = await callLoader(requested).catch((e: unknown) => e);
    expect(thrown).toBeInstanceOf(Response);
    const res = thrown as Response;
    expect(res.status).toBe(301);
    expect(new URL(res.headers.get("Location") ?? "").pathname).toBe("/film/12345-the-odyssey");
  });

  it("does not redirect when the URL is already canonical", async () => {
    server.use(http.get(`${BACKEND}/films/12345-the-odyssey`, () => HttpResponse.json(film)));
    const data = await callLoader("12345-the-odyssey");
    expect(data.film.ref).toBe("12345-the-odyssey");
  });

  it("keeps the query string when it redirects", async () => {
    server.use(http.get(`${BACKEND}/films/12345`, () => HttpResponse.json(film)));
    const thrown = (await callLoader("12345", "?utm_source=x").catch(
      (e: unknown) => e,
    )) as Response;
    const url = new URL(thrown.headers.get("Location") ?? "");
    expect(url.pathname).toBe("/film/12345-the-odyssey");
    expect(url.search).toBe("?utm_source=x");
  });
});

describe("film route meta", () => {
  it("builds the head from film data including the poster OG image", () => {
    const tags = meta({
      loaderData: { film },
      location: { pathname: "/film/the-odyssey-2026" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ title: "The Odyssey (2026) — backlotter" });
    expect(tags.some((t) => "property" in t && t.property === "og:image")).toBe(true);
    expect(tags.some((t) => "tagName" in t && t.tagName === "link" && t.rel === "canonical")).toBe(
      true,
    );
  });

  it("returns a noindex head when the film is missing", () => {
    const tags = meta({
      loaderData: undefined,
      location: { pathname: "/film/missing" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ name: "robots", content: "noindex" });
  });

  it("uses the newest event's summary for the description, regardless of array order", () => {
    const outOfOrder: FilmDetail = {
      ...film,
      day_groups: [
        {
          day: "2026-06-01",
          heading: "Monday, June 1, 2026",
          news_events: [
            {
              event_id: "evt-3",
              event_type: "trailer",
              confidence: "confirmed",
              created_at: "2026-06-01T00:00:00Z",
              occurred_at: "2026-06-01T00:00:00Z",
              summary: "Newest: trailer dropped.",
              summary_edited: false,
              status: "published",
              superseded_by: null,
              video_key: null,
              provenance: "story",
              sources: [],
            },
          ],
          tmdb_events: [],
        },
        {
          day: "2025-01-01",
          heading: "Wednesday, January 1, 2025",
          news_events: [
            {
              event_id: "evt-4",
              event_type: "casting",
              confidence: "confirmed",
              created_at: "2025-01-01T00:00:00Z",
              occurred_at: "2025-01-01T00:00:00Z",
              summary: "Oldest: casting announced.",
              summary_edited: false,
              status: "published",
              superseded_by: null,
              video_key: null,
              provenance: "story",
              sources: [],
            },
          ],
          tmdb_events: [],
        },
      ],
    };
    const tags = meta({
      loaderData: { film: outOfOrder },
      location: { pathname: "/film/the-odyssey-2026" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ name: "description", content: "Newest: trailer dropped." });
  });
});

/** Wraps a Stub (from createRoutesStub) with the providers EventCard needs
 *  (QueryClientProvider + AuthProvider). The Stub already provides data-router context,
 *  so useRevalidator resolves; useAuth resolves via the AuthProvider + QueryClient.
 *  Default MSW /me returns 401 → user=null → isAdmin=false, so admin controls stay hidden. */
function renderStub(Stub: React.ComponentType<{ initialEntries: string[] }>, path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={[path]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("film route render", () => {
  it("renders the arc, the timeline newest-first, and outbound source links", async () => {
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");

    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.getByText("Released")).toBeInTheDocument(); // ArcStepper renders all 7 labels; "Released" is always present
    const summaries = screen.getAllByText(/announced|dropped/);
    expect(summaries[0].textContent).toContain("Trailer dropped.");
    expect(summaries[1].textContent).toContain("Casting announced.");
    const link = screen.getByRole("link", { name: "Deadline" });
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener"); // One flat list: no day or group heading inside the section (NEU-3085 D-1).
    const updates = screen
      .getByRole("heading", { name: "Latest updates" })
      .closest("section") as HTMLElement;
    expect(
      within(updates)
        .getAllByRole("heading")
        .map((h) => h.textContent),
    ).toEqual(["Latest updates"]);
  });

  it("follows the page's order and states (NEU-3071)", async () => {
    const full: FilmDetail = {
      ...film,
      release_dates: [
        {
          country: "US",
          release_type: 3,
          type_label: "Wide",
          date: "2026-07-17T00:00:00Z",
          certification: "PG-13",
        },
      ],
    };
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film: full }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    await screen.findByRole("heading", { name: "The Odyssey" });

    const sections = screen.getAllByRole("heading", { level: 2 });
    expect(sections.map((h) => h.textContent)).toEqual([
      "Plot",
      "Latest updates",
      "Release dates",
      "Cast",
      "Crew",
      "Details",
    ]);
    // Open: everything down to the cast. Closed: crew and details, the only disclosures left.
    const closed = Array.from(document.querySelectorAll("details"));
    expect(closed.map((d) => d.querySelector("h2")?.textContent)).toEqual(["Crew", "Details"]);
    for (const d of closed) expect(d).not.toHaveAttribute("open");
  });

  it("shows no empty section or gap for a film with nothing but its record (D-9)", async () => {
    const bare: FilmDetail = {
      ...film,
      day_groups: [],
      overview: null,
      cast: [],
      crew: [],
      release_dates: [],
    };
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film: bare }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    await screen.findByRole("heading", { name: "The Odyssey" });

    // Details always shows: it always holds the TMDB link.
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Details",
    ]);
    expect(screen.queryByText(/no updates yet/i)).toBeNull();
    // No trailer, no film id, not out: no row of buttons either.
    expect(screen.queryByRole("button", { name: /trailer/i })).toBeNull();
  });

  it("puts every cast member and every update in the server-rendered HTML (D-6)", () => {
    const many: FilmDetail = {
      ...film,
      cast: Array.from({ length: 12 }, (_, i) => ({
        name: `Actor ${i + 1}`,
        character: null,
        profile_path: null,
      })),
      day_groups: [
        {
          day: "2026-06-01",
          heading: "Monday, June 1, 2026",
          news_events: Array.from({ length: 9 }, (_, i) => ({
            ...film.day_groups[0].news_events[0],
            event_id: `evt-${i + 1}`,
            summary: `Update ${i + 1}.`,
          })),
          tmdb_events: [],
        },
      ],
    };
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, HydrateFallback: () => null },
    ]);
    const html = renderToString(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub
            initialEntries={["/film/the-odyssey-2026"]}
            hydrationData={{ loaderData: { "0": { film: many } } }}
          />
        </AuthProvider>
      </QueryClientProvider>,
    );
    const doc = new DOMParser().parseFromString(html, "text/html");
    const text = doc.body.textContent ?? "";
    for (let i = 1; i <= 12; i++) expect(text).toContain(`Actor ${i}`);
    for (let i = 1; i <= 9; i++) expect(doc.getElementById(`event-evt-${i}`)).not.toBeNull();
    // Folded, not left out: seven cast rows and four updates are hidden.
    expect(doc.querySelectorAll("li[hidden]")).toHaveLength(7 + 4);
  });

  it("renders the not-found error boundary on a 404", async () => {
    const Stub = createRoutesStub([
      {
        path: "/film/:slug",
        Component: FilmPage,
        ErrorBoundary,
        loader: () => {
          throw new Response(null, { status: 404 });
        },
      },
    ]);
    renderStub(Stub, "/film/missing");
    expect(await screen.findByText(/film not found/i)).toBeInTheDocument();
  });

  // NEU-2322: the rate-limited 429 the loader throws renders the busy page, not "not found".
  it("renders the busy page when the loader threw the rate-limited 429", async () => {
    const Stub = createRoutesStub([
      {
        path: "/film/:slug",
        Component: FilmPage,
        ErrorBoundary,
        loader: () => {
          throw new Response(null, {
            status: 429,
            statusText: "Too Many Requests",
            headers: { "Retry-After": "7" },
          });
        },
      },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "Busy right now" })).toBeInTheDocument();
  });

  it("renders the release-dates section when the film has release dates", async () => {
    const filmWithDates: FilmDetail = {
      ...film,
      release_dates: [
        {
          country: "US",
          release_type: 3,
          type_label: "Wide",
          date: "2026-06-25T00:00:00Z",
          certification: "PG-13",
        },
      ],
    };
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film: filmWithDates }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.getByText("Wide")).toBeInTheDocument();
    expect(screen.getByText("Jun 25, 2026")).toBeInTheDocument();
  });

  it("renders the US home-release row alongside the theatrical ones", async () => {
    const filmWithHomeRelease: FilmDetail = {
      ...film,
      release_dates: [
        {
          country: "US",
          release_type: 3,
          type_label: "Wide",
          date: "2026-06-25T00:00:00Z",
          certification: "PG-13",
        },
        {
          country: "US",
          release_type: 4,
          type_label: "Digital",
          date: "2026-08-12T00:00:00Z",
          certification: null,
        },
      ],
    };
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film: filmWithHomeRelease }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.getByText("Digital")).toBeInTheDocument();
    expect(screen.getByText("Aug 12, 2026")).toBeInTheDocument();
  });

  it("links to TMDB's watch page when the loader says the film is out (D-1542.8)", async () => {
    const Stub = createRoutesStub([
      {
        path: "/film/:slug",
        Component: FilmPage,
        loader: () => ({ film, watchable: true }),
      },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("link", { name: "Where to watch (TMDB)" })).toHaveAttribute(
      "href",
      "https://www.themoviedb.org/movie/603/watch?locale=US",
    );
    // The where-to-watch box is gone (ADR-0023): no heading, no provider names, no credit.
    expect(screen.queryByRole("heading", { name: /where to watch/i })).toBeNull();
    expect(screen.queryByText(/JustWatch/)).toBeNull();
  });

  it("has no watch link before the film is out", async () => {
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film, watchable: false }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /where to watch/i })).toBeNull();
  });

  it("omits the release-dates heading when release_dates is empty", async () => {
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /release dates/i })).toBeNull();
    expect(screen.getByText("Released")).toBeInTheDocument(); // ArcStepper still renders
  });

  it("renders the director in the header and the cast section with member names", async () => {
    const Stub = createRoutesStub([
      { path: "/film/:slug", Component: FilmPage, loader: () => ({ film }) },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.getAllByText("Christopher Nolan").length).toBeGreaterThanOrEqual(2); // director now in FilmHeader + FilmCrew
    expect(screen.getByRole("heading", { name: "Cast" })).toBeInTheDocument();
    expect(screen.getByText("Timothée Chalamet")).toBeInTheDocument();
    expect(screen.getByText(/Telemachus/)).toBeInTheDocument();
  });

  it("omits the cast section when cast is empty", async () => {
    const Stub = createRoutesStub([
      {
        path: "/film/:slug",
        Component: FilmPage,
        loader: () => ({ film: { ...film, cast: [], crew: [] } }),
      },
    ]);
    renderStub(Stub, "/film/the-odyssey-2026");
    expect(await screen.findByRole("heading", { name: "The Odyssey" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Cast" })).toBeNull();
    expect(screen.queryByText("Timothée Chalamet")).toBeNull();
  });
});
