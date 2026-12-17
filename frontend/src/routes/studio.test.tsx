import { Link, RouterContextProvider, createRoutesStub, useLoaderData } from "react-router";
import { renderToString } from "react-dom/server";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { followGraphHandlers, makeFollow } from "@/test/msw/follows";
import { entityEventsHandler, makeEvent } from "@/test/msw/entity-events";
import { EMPTY_ACTIVITY } from "@/api/public";
import { cloudflareContext, type AppEnv } from "@/lib/load-context";
import StudioPage, { ErrorBoundary, loader, meta } from "@/routes/studio";
import type { CompanyDetail, EntityEventsPage, FilmRow, Follow } from "@/api/types";
import { ENTITY_PAGE_EMPTY } from "@/components/entity/EntityPageBody";

const BACKEND = "https://api.upmovies.localhost";

/** Overrides for one `callLoader` call: Worker env extras and inbound request headers. */
type LoaderCall = { env?: Partial<AppEnv>; headers?: Record<string, string> };

const filmRow = (overrides: Partial<FilmRow> = {}): FilmRow => ({
  id: "11111111-1111-4111-8111-111111111111",
  tmdb_id: 603,
  ref: "603-the-odyssey",
  slug: "the-odyssey",
  title: "The Odyssey",
  poster_path: "/poster.jpg",
  headline_release: { date: "2026-07-17", kind: "upcoming", country: "US", bucket: "wide" },
  ...overrides,
});

const company: CompanyDetail = {
  ref: "33-universal-pictures",
  id: 33,
  name: "Universal Pictures",
  logo_path: "/universal.png",
  upcoming: [filmRow()],
  recent: [
    filmRow({
      id: "22222222-2222-4222-8222-222222222222",
      tmdb_id: 604,
      ref: "604-a-quiet-year",
      slug: "a-quiet-year",
      title: "A Quiet Year",
      headline_release: { date: "2026-02-02", kind: "released", country: "US", bucket: "limited" },
    }),
  ],
};

/** `n` distinct rows, each `overrides` applied: "Film 1" to "Film n". */
const filmRows = (n: number, overrides: Partial<FilmRow> = {}, prefix = "Film"): FilmRow[] =>
  Array.from({ length: n }, (_, i) =>
    filmRow({
      id: `${prefix}-${i + 1}`,
      tmdb_id: 1000 + i,
      ref: `${1000 + i}-${prefix.toLowerCase()}-${i + 1}`,
      slug: `${prefix.toLowerCase()}-${i + 1}`,
      title: `${prefix} ${i + 1}`,
      ...overrides,
    }),
  );

/** A film with no date, at `stage`. */
const undated = (title: string, stage: FilmRow["arc_stage"]): FilmRow =>
  filmRow({
    id: `undated-${title}`,
    tmdb_id: 2000 + title.length,
    ref: `2000-${title.toLowerCase()}`,
    title,
    headline_release: null,
    production_countries: ["USA"],
    arc_stage: stage,
  });

/** The text of every section heading (h2) on the page, in order. */
const sectionHeadings = () =>
  screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);

function contextWithEnv(env: Partial<AppEnv> = {}) {
  const context = new RouterContextProvider();
  context.set(cloudflareContext, { env: { API_BASE_URL: BACKEND, ...env } });
  return context;
}

function callLoader(ref: string, search = "", { env, headers }: LoaderCall = {}) {
  return loader({
    request: new Request(`https://upmovies.example/studio/${ref}${search}`, { headers }),
    context: contextWithEnv(env),
    params: { ref },
  } as unknown as Parameters<typeof loader>[0]);
}

describe("studio route loader", () => {
  it("fetches the company detail by ref", async () => {
    server.use(
      http.get(`${BACKEND}/companies/33-universal-pictures`, () => HttpResponse.json(company)),
    );
    const data = await callLoader("33-universal-pictures");
    expect(data.company.name).toBe("Universal Pictures");
  });

  it("signs the fetch and forwards the visitor IP when the secret is set", async () => {
    let captured: Headers | undefined;
    server.use(
      http.get(`${BACKEND}/companies/33-universal-pictures`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json(company);
      }),
    );
    await callLoader("33-universal-pictures", "", {
      env: { SSR_ORIGIN_SECRET: "s3cret" },
      headers: { "CF-Connecting-IP": "203.0.113.7" },
    });
    expect(captured?.get("X-Backlotter-Origin")).toBe("s3cret");
    expect(captured?.get("X-Backlotter-Client-IP")).toBe("203.0.113.7");
  });

  it("throws a 404 Response for a company the catalog does not hold", async () => {
    server.use(
      http.get(`${BACKEND}/companies/missing`, () => new HttpResponse(null, { status: 404 })),
    );
    await expect(callLoader("missing")).rejects.toMatchObject({ status: 404 });
  });

  // The person page's rule, for the same reason: the ref resolves on its leading id, so a bare
  // id and a ref built from a name TMDB has since corrected both land here.
  it.each([
    ["a bare id", "33"],
    ["a stale decorative half", "33-universal"],
  ])("301s %s to the canonical ref", async (_label, requested) => {
    server.use(http.get(`${BACKEND}/companies/${requested}`, () => HttpResponse.json(company)));

    const thrown = await callLoader(requested).catch((e: unknown) => e);
    expect(thrown).toBeInstanceOf(Response);
    const res = thrown as Response;
    expect(res.status).toBe(301);
    expect(new URL(res.headers.get("Location") ?? "").pathname).toBe(
      "/studio/33-universal-pictures",
    );
  });

  it("does not redirect when the URL is already canonical", async () => {
    server.use(
      http.get(`${BACKEND}/companies/33-universal-pictures`, () => HttpResponse.json(company)),
    );
    await expect(callLoader("33-universal-pictures")).resolves.toBeTruthy();
  });
});

describe("studio route meta", () => {
  const description = (detail: CompanyDetail) =>
    meta({
      loaderData: { company: detail },
      location: { pathname: "/studio/33-universal-pictures" },
    } as unknown as Parameters<typeof meta>[0]).find(
      (tag) => "name" in tag && tag.name === "description",
    );

  it("counts only the upcoming films with a date (NEU-3070 D-11)", () => {
    expect(
      description({ ...company, upcoming: [filmRow(), undated("Rumor", "in_development")] }),
    ).toEqual({
      name: "description",
      content:
        "1 upcoming film from Universal Pictures, with release dates and what we know so far.",
    });
  });

  it("counts several dated films in the plural", () => {
    expect(
      description({ ...company, upcoming: [...filmRows(3), undated("Rumor", "in_development")] }),
    ).toEqual({
      name: "description",
      content:
        "3 upcoming films from Universal Pictures, with release dates and what we know so far.",
    });
  });

  it("says a studio whose films all lack a date has them in the works", () => {
    const only = { ...company, recent: [] };
    expect(description({ ...only, upcoming: [undated("Rumor", "in_development")] })).toEqual({
      name: "description",
      content: "1 film in the works from Universal Pictures, with no release date yet.",
    });
    expect(
      description({
        ...only,
        upcoming: [undated("Rumor", "in_development"), undated("Wrap", "wrapped")],
      }),
    ).toEqual({
      name: "description",
      content: "2 films in the works from Universal Pictures, with no release dates yet.",
    });
  });

  it("falls back to naming the page for a studio with no films", () => {
    expect(description({ ...company, upcoming: [], recent: [] })).toEqual({
      name: "description",
      content: "Release dates and recent releases from the studio Universal Pictures.",
    });
  });

  it("titles the page with the name and counts the upcoming films", () => {
    const tags = meta({
      loaderData: { company },
      location: { pathname: "/studio/33-universal-pictures" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ title: "Universal Pictures — backlotter" });
    expect(tags).toContainEqual({
      name: "description",
      content:
        "1 upcoming film from Universal Pictures, with release dates and what we know so far.",
    });
  });

  it("noindexes a studio that did not resolve", () => {
    const tags = meta({
      loaderData: undefined,
      location: { pathname: "/studio/missing" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ name: "robots", content: "noindex" });
  });
});

function renderPage(
  detail: CompanyDetail = company,
  { entitled = true, follows = [] as Follow[], activity = EMPTY_ACTIVITY } = {},
) {
  const graph = followGraphHandlers({ follows });
  server.use(meHandler({ entitled }), ...graph.handlers);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    {
      path: "/studio/:ref",
      Component: StudioPage,
      loader: () => ({ company: detail, activity }),
    },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={[`/studio/${detail.ref}`]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return graph;
}

beforeEach(() => localStorage.clear());

describe("studio page", () => {
  it("heads the page with the name and calls it a Studio", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { name: "Universal Pictures" })).toHaveClass(
      "name-heading",
    );
    expect(screen.getByRole("heading", { name: /^upcoming/i })).not.toHaveClass("name-heading");
    expect(screen.getByText("Studio")).toBeInTheDocument();
  });

  it("renders both sections, each row linking to the film, with no tier badge", async () => {
    renderPage();

    const upcomingHeading = await screen.findByRole("heading", { name: /upcoming \(1\)/i });
    const upcoming = upcomingHeading.parentElement as HTMLElement;
    expect(within(upcoming).getByRole("link", { name: "The Odyssey" })).toHaveAttribute(
      "href",
      "/film/603-the-odyssey",
    );

    const recent = screen.getByRole("heading", { name: /recently released \(1\)/i })
      .parentElement as HTMLElement;
    expect(within(recent).getByRole("link", { name: "A Quiet Year" })).toHaveAttribute(
      "href",
      "/film/604-a-quiet-year",
    );

    // The tier badges are being retired (EF-18): a studio credit has no tier to narrow, so no
    // row carries one — and there are no tier radios anywhere any more, on this page or the
    // person page, since a follow became binary (EF-1).
    for (const label of ["Lead", "Major", "Any"]) {
      expect(screen.queryByText(label)).not.toBeInTheDocument();
    }
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("previews the cards a follow would deliver, and pages them", async () => {
    // EF-18: the section is the argument for the button above it. The first page is the
    // loader's; "Load more" reads the entity's own `/events` route from the browser.
    const cards = [
      makeEvent({ summary: "FIRST_CARD" }),
      makeEvent({
        event_id: "e2222222-2222-4222-8222-222222222222",
        summary: "SECOND_CARD",
        created_at: "2026-09-19T10:00:00Z",
        occurred_at: "2026-09-19T10:00:00Z",
      }),
    ];
    server.use(entityEventsHandler("company", cards));
    renderPage(company, { activity: { items: [cards[0]], next_cursor: "1" } });

    expect(await screen.findByText(/FIRST_CARD/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText(/SECOND_CARD/)).toBeInTheDocument();
  });

  it("leads with recent activity, then Upcoming, Recently released and No release date yet", async () => {
    renderPage(
      { ...company, upcoming: [filmRow(), undated("Rumor", "in_development")] },
      { activity: { items: [makeEvent()], next_cursor: null } },
    );
    await screen.findByRole("heading", { name: /^Recent activity/ });
    expect(sectionHeadings()).toEqual([
      "Recent activity (1)",
      "Upcoming (1)",
      "Recently released (1)",
      "No release date yet (1)",
    ]);
    // One flat list: no day or group heading inside the section (NEU-3085 D-1).
    const activity = screen
      .getByRole("heading", { name: "Recent activity (1)" })
      .closest("section") as HTMLElement;
    expect(
      within(activity)
        .getAllByRole("heading")
        .map((h) => h.textContent),
    ).toEqual(["Recent activity (1)"]);
  });

  it("lists a film with no date only under No release date yet, giving its stage", async () => {
    renderPage({
      ...company,
      recent: [],
      upcoming: [
        filmRow(),
        undated("Wrap", "wrapped"),
        undated("Shoot", "shooting"),
        undated("Rumor", "in_development"),
      ],
    });
    const undatedSection = (await screen.findByRole("heading", { name: "No release date yet (3)" }))
      .parentElement as HTMLElement;
    const rows = within(undatedSection).getAllByRole("listitem");
    expect(rows.map((row) => within(row).getByRole("link").textContent)).toEqual([
      "Wrap (USA)",
      "Shoot (USA)",
      "Rumor (USA)",
    ]);
    expect(within(rows[0]).getByText("Wrapped")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Shooting")).toBeInTheDocument();
    expect(within(rows[2]).getByText("In development")).toBeInTheDocument();
    expect(screen.queryByText("No date yet")).not.toBeInTheDocument();

    const upcoming = screen.getByRole("heading", { name: "Upcoming (1)" })
      .parentElement as HTMLElement;
    expect(within(upcoming).getAllByRole("listitem")).toHaveLength(1);
  });

  it("shows no section with nothing in it (NEU-3070 D-9)", async () => {
    renderPage({ ...company, recent: [] });
    await screen.findByRole("heading", { name: "Upcoming (1)" });
    expect(sectionHeadings()).toEqual(["Upcoming (1)"]);
    expect(screen.queryByText(ENTITY_PAGE_EMPTY)).not.toBeInTheDocument();
  });

  it("says once that a studio with nothing at all has nothing", async () => {
    renderPage({ ...company, upcoming: [], recent: [] });
    expect(await screen.findByText(ENTITY_PAGE_EMPTY)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 2 })).not.toBeInTheDocument();
  });

  it("folds each list at its own limit, with no pointless Show all", async () => {
    renderPage({ ...company, upcoming: filmRows(8), recent: filmRows(5, {}, "Old") });
    await screen.findByRole("heading", { name: "Upcoming (8)" });
    // Eight upcoming fold to five; five recent do not fold to three, which would hide two.
    expect(screen.getAllByRole("button", { name: /^Show all/ }).map((b) => b.textContent)).toEqual([
      "Show all 8",
    ]);
  });

  it("starts every list folded again on a move to another studio", async () => {
    const other: CompanyDetail = { ...company, ref: "34-other", id: 34, name: "Other" };
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    server.use(meHandler({ entitled: true }), ...followGraphHandlers({ follows: [] }).handlers);
    const Stub = createRoutesStub([
      {
        path: "/studio/:ref",
        loader: ({ params }) => ({
          company: { ...(params.ref === other.ref ? other : company), upcoming: filmRows(8) },
          activity: EMPTY_ACTIVITY as EntityEventsPage,
        }),
        Component: () => (
          <>
            <Link to={`/studio/${other.ref}`}>Other studio</Link>
            <StudioPage
              {...({ loaderData: useLoaderData() } as unknown as Parameters<typeof StudioPage>[0])}
            />
          </>
        ),
      },
    ]);
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={[`/studio/${company.ref}`]} />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await userEvent.click(await screen.findByRole("button", { name: "Show all 8" }));
    expect(screen.getByRole("button", { name: "Show fewer" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("link", { name: "Other studio" }));
    expect(await screen.findByRole("heading", { name: "Other" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show all 8" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  it("puts every film and every loaded card in the server-rendered HTML", () => {
    const cards = Array.from({ length: 9 }, (_, i) =>
      makeEvent({ event_id: `card-${i + 1}`, summary: `Card ${i + 1}` }),
    );
    const detail = {
      ...company,
      upcoming: [...filmRows(8), undated("Rumor", "in_development")],
      recent: filmRows(6, {}, "Old"),
    };
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      { path: "/studio/:ref", Component: StudioPage, HydrateFallback: () => null },
    ]);
    const html = renderToString(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub
            initialEntries={[`/studio/${company.ref}`]}
            hydrationData={{
              loaderData: {
                "0": { company: detail, activity: { items: cards, next_cursor: null } },
              },
            }}
          />
        </AuthProvider>
      </QueryClientProvider>,
    );
    const doc = new DOMParser().parseFromString(html, "text/html");
    const hrefs = [...doc.querySelectorAll("a")].map((a) => a.getAttribute("href"));
    for (const film of [...detail.upcoming, ...detail.recent]) {
      expect(hrefs).toContain(`/film/${film.ref}`);
    }
    for (let i = 1; i <= 9; i++) expect(doc.getElementById(`event-card-${i}`)).not.toBeNull();
    // Folded, not left out: four cards, three upcoming films and three recent ones are hidden.
    expect(doc.querySelectorAll("li[hidden]")).toHaveLength(4 + 3 + 3);
  });

  it("follows the studio as a company, keyed on the TMDB id", async () => {
    const graph = renderPage();

    await userEvent.click(await screen.findByRole("button", { name: "Follow Universal Pictures" }));

    await waitFor(() => expect(graph.follows).toHaveLength(1));
    expect(graph.follows[0]).toMatchObject({ entity_type: "company", entity_id: "33" });
  });

  it("unfollows a studio already followed", async () => {
    const existing = makeFollow({
      entity_type: "company",
      entity_id: "33",
      name: "Universal Pictures",
    });
    const graph = renderPage(company, { follows: [existing] });

    await userEvent.click(
      await screen.findByRole("button", { name: "Unfollow Universal Pictures" }),
    );

    await waitFor(() => expect(graph.follows).toHaveLength(0));
  });

  it("disables the button for a visitor who cannot follow anything yet", async () => {
    renderPage(company, { entitled: false });
    // The locked button renders in place of the live one (D-41) rather than disappearing:
    // someone deciding whether they want a subscription should see what it would give them.
    expect(await screen.findByRole("button", { name: "Follow Universal Pictures" })).toBeDisabled();
  });
});

describe("studio route ErrorBoundary", () => {
  it("says the studio was not found for a 404", async () => {
    const Stub = createRoutesStub([
      {
        path: "/studio/:ref",
        Component: StudioPage,
        ErrorBoundary,
        loader: () => {
          throw new Response(null, { status: 404 });
        },
      },
    ]);
    render(<Stub initialEntries={["/studio/missing"]} />);
    expect(await screen.findByRole("heading", { name: /studio not found/i })).toBeInTheDocument();
  });
});
