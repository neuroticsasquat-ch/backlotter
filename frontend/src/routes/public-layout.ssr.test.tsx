import { act } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { hydrateRoot } from "react-dom/client";
import {
  createMemoryRouter,
  createStaticHandler,
  createStaticRouter,
  RouterProvider,
  StaticRouterProvider,
  useLoaderData,
  type RouteObject,
} from "react-router";
import { delay, http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { feed } from "@/test/feed-fixtures";
import { accountQueryClient } from "@/components/layout/HeaderAccount";
import PublicLayout, { loader as layoutLoader, publicQueryClient } from "@/routes/public-layout";
import FeedPage from "@/routes/feed";
import FilmPage from "@/routes/film";
import { FOLLOW_CUE } from "@/components/follow/access";
import type { FilmDetail } from "@/api/types";

/** A film the page can render with nothing else loaded: an id, so the Follow button and its cue
 *  apply, and no updates or dates, which are not under test here. */
const film: FilmDetail = {
  id: "11111111-1111-4111-8111-111111111111",
  ref: "the-odyssey-2026",
  title: "The Odyssey",
  release_date: "2026-07-17",
  release_year: 2026,
  poster_path: null,
  arc_stage: "shooting",
  day_groups: [],
  overview: null,
  tagline: null,
  runtime: null,
  genres: [],
  production_countries: [],
  vote_average: null,
  vote_count: null,
  original_language: "en",
  backdrop_path: null,
  production_companies: [],
  collection: null,
  release_dates: [],
  alternative_titles: [],
  cast: [],
  crew: [],
  tmdb_id: 603,
  imdb_id: null,
};

/**
 * `/` through a server render and a hydration, with and without the timeline hint (NEU-1468).
 *
 * The route objects mirror what framework mode builds from `routes.ts`: the real layout loader
 * and components, with `loaderData` handed in as a prop the way the route-module wrapper does.
 * The page's own loader is stood in for, since what it fetches is not what is under test.
 */
const routes: RouteObject[] = [
  {
    id: "routes/public-layout",
    path: "/",
    loader: ({ request }) =>
      layoutLoader({ request } as unknown as Parameters<typeof layoutLoader>[0]),
    Component: () => (
      <PublicLayout loaderData={useLoaderData() as ReturnType<typeof layoutLoader>} />
    ),
    children: [
      {
        id: "routes/feed",
        index: true,
        loader: () => ({ feed }),
        Component: () => (
          <FeedPage
            {...({ loaderData: useLoaderData() } as unknown as Parameters<typeof FeedPage>[0])}
          />
        ),
      },
      {
        id: "routes/film",
        path: "film/:ref",
        loader: () => ({ film, watchable: false }),
        Component: () => (
          <FilmPage
            {...({ loaderData: useLoaderData() } as unknown as Parameters<typeof FilmPage>[0])}
          />
        ),
      },
    ],
  },
];

async function serverRender(headers: Record<string, string>, path = "/") {
  const handler = createStaticHandler(routes);
  const context = await handler.query(
    new Request(`https://backlotter.example${path}`, { headers }),
  );
  if (context instanceof Response) throw new Error("unexpected redirect");
  const router = createStaticRouter(handler.dataRoutes, context);
  const html = renderToString(
    <StaticRouterProvider router={router} context={context} hydrate={false} />,
  );
  return { html, loaderData: context.loaderData };
}

/** The bottom bar's items in the markup, by their text (NEU-3079). */
function barItems(doc: HTMLElement) {
  const bar = doc.querySelector('nav[aria-label="Mobile navigation"].bottom-bar');
  return [...(bar?.querySelectorAll("li") ?? [])].map(
    (li) => li.querySelector("a, button")?.textContent,
  );
}

/** A fresh document for the markup, as a browser would parse it. */
function parse(html: string) {
  const container = document.createElement("div");
  container.innerHTML = html;
  return container;
}

describe("server render of / (NEU-1468)", () => {
  beforeEach(() => {
    // The two module-level clients stand in for a fresh isolate and a fresh tab.
    publicQueryClient.clear();
    accountQueryClient.clear();
    // Held open: the server never sees an answer, and hydration must happen before one lands.
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await delay(200);
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
  });
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("renders the timeline skeleton for a request carrying the hint", async () => {
    const { html } = await serverRender({ Cookie: "session=x; timeline_hint=1" });
    const doc = parse(html);

    const headings = [...doc.querySelectorAll("h1")].map((h) => h.textContent);
    expect(headings).toContain("My feed");
    expect(headings).not.toContain("All updates");
    expect(doc.querySelector('[aria-label="Loading your timeline"]')).not.toBeNull();
    // The nav's two-item form, from the first byte.
    const nav = doc.querySelector('nav[aria-label="Primary navigation"]');
    expect([...(nav?.querySelectorAll("a") ?? [])].map((a) => a.textContent)).toEqual([
      "My feed",
      "All updates",
      "Calendar",
    ]);
    // And the bottom bar's three pages, from the first byte.
    expect(barItems(doc)).toEqual(["My feed", "All updates", "Calendar", "Search"]);
  });

  it("renders the global feed for a request without it, as before", async () => {
    const { html } = await serverRender({ Cookie: "session=x" });
    const doc = parse(html);

    const headings = [...doc.querySelectorAll("h1")].map((h) => h.textContent);
    expect(headings).toContain("All updates");
    expect(headings).not.toContain("My feed");
    expect(doc.querySelector('[aria-label="Loading your timeline"]')).toBeNull();
    // The bottom bar's two pages (NEU-3079).
    expect(barItems(doc)).toEqual(["Updates", "Calendar", "Search"]);
  });

  it.each([
    ["with the hint", { Cookie: "timeline_hint=1" }],
    ["without the hint", {}],
  ])("hydrates %s without a mismatch", async (_, headers) => {
    const { html, loaderData } = await serverRender(headers);
    // The jar is left empty on purpose: hydration must read the loader's answer (the server
    // snapshot), and a hydration pass that read the jar instead would mismatch the hinted case.
    const container = document.body.appendChild(parse(html));
    const recoverable = vi.fn();
    const consoleError = vi.spyOn(console, "error");

    const router = createMemoryRouter(routes, { hydrationData: { loaderData } });
    await act(async () => {
      hydrateRoot(container, <RouterProvider router={router} />, {
        onRecoverableError: recoverable,
      });
    });

    expect(recoverable).not.toHaveBeenCalled();
    expect(consoleError.mock.calls.flat().join(" ")).not.toMatch(/hydrat|did not match/i);
  });
});

/**
 * A film page through a server render and a hydration (NEU-3086, D-7). The server cannot know
 * what anyone follows, so it renders the follow cue without the timeline hint and leaves it out
 * with it. Either way the first client paint must agree.
 */
describe("server render of a film page's follow cue (NEU-3086)", () => {
  const path = `/film/${film.ref}`;

  beforeEach(() => {
    publicQueryClient.clear();
    accountQueryClient.clear();
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await delay(200);
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
  });
  afterEach(() => {
    document.body.innerHTML = "";
    vi.restoreAllMocks();
  });

  it("renders the cue for a request without the hint", async () => {
    const { html } = await serverRender({}, path);
    expect(parse(html).textContent).toContain(FOLLOW_CUE);
  });

  it("leaves the cue out for a request with the hint", async () => {
    const { html } = await serverRender({ Cookie: "timeline_hint=1" }, path);
    const doc = parse(html);
    expect(doc.querySelector("h1")?.textContent).toBe("The Odyssey");
    expect(doc.textContent).not.toContain(FOLLOW_CUE);
  });

  it.each([
    ["with the hint", { Cookie: "timeline_hint=1" }],
    ["without the hint", {}],
  ])("hydrates %s without a mismatch", async (_, headers) => {
    const { html, loaderData } = await serverRender(headers, path);
    const container = document.body.appendChild(parse(html));
    const recoverable = vi.fn();
    const consoleError = vi.spyOn(console, "error");

    const router = createMemoryRouter(routes, {
      initialEntries: [path],
      hydrationData: { loaderData },
    });
    await act(async () => {
      hydrateRoot(container, <RouterProvider router={router} />, {
        onRecoverableError: recoverable,
      });
    });

    expect(recoverable).not.toHaveBeenCalled();
    expect(consoleError.mock.calls.flat().join(" ")).not.toMatch(/hydrat|did not match/i);
  });
});
