import { RouterContextProvider, createRoutesStub } from "react-router";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { delay, http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";
import { server } from "@/test/msw/server";
import { env } from "@/env";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import { billingOnPolicy } from "@/test/msw/signup-policy";
import { emptyTimelineHandler, timelineHandler } from "@/test/msw/timeline";
import { dayItem, feed } from "@/test/feed-fixtures";
import { activeImportHandler, makeImportJob } from "@/test/msw/imports";
import { cloudflareContext, type AppEnv } from "@/lib/load-context";
import { AuthProvider, useAuth } from "@/components/AuthContext";
import { useToggleFollow } from "@/api/me";
import FeedPage, { loader, meta } from "@/routes/feed";
import { TimelineOrFeed } from "@/components/feed/TimelineOrFeed";
import type { AuthedUser, FeedDayItem } from "@/api/types";
import { readTimelineHint, TimelineHintContext, writeTimelineHint } from "@/lib/timeline-hint";
import { UPDATE_SOURCES_LABEL, UPDATE_SOURCES_TITLE } from "@/components/feed/UpdateSourcesInfo";

const BACKEND = "https://api.upmovies.localhost";

/** Overrides for one `callLoader` call: Worker env extras and inbound request headers. */
type LoaderCall = { env?: Partial<AppEnv>; headers?: Record<string, string> };

function contextWithEnv(env: Partial<AppEnv> = {}) {
  const context = new RouterContextProvider();
  context.set(cloudflareContext, { env: { API_BASE_URL: BACKEND, ...env } });
  return context;
}

function callLoader({ env, headers }: LoaderCall = {}) {
  return loader({
    request: new Request("https://upmovies.example/", { headers }),
    context: contextWithEnv(env),
    params: {},
  } as unknown as Parameters<typeof loader>[0]);
}

describe("feed route loader", () => {
  it("signs the fetch and forwards the visitor IP when the secret is set", async () => {
    let captured: Headers | undefined;
    server.use(
      http.get(`${BACKEND}/feed/grouped`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json(feed);
      }),
    );
    await callLoader({
      env: { SSR_ORIGIN_SECRET: "s3cret" },
      headers: { "CF-Connecting-IP": "203.0.113.7" },
    });
    expect(captured?.get("X-Backlotter-Origin")).toBe("s3cret");
    expect(captured?.get("X-Backlotter-Client-IP")).toBe("203.0.113.7");
  });

  it("sends no signing headers when the secret is unset", async () => {
    let captured: Headers | undefined;
    server.use(
      http.get(`${BACKEND}/feed/grouped`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json(feed);
      }),
    );
    await callLoader({ headers: { "CF-Connecting-IP": "203.0.113.7" } });
    expect(captured?.get("X-Backlotter-Origin")).toBeNull();
    expect(captured?.get("X-Backlotter-Client-IP")).toBeNull();
  });

  it("server-renders the same three days the client pages by (NEU-3075)", async () => {
    // The client's "View more" asks for three as well (`GlobalFeed.test.tsx`); the API's own
    // default of 10 must never be what the server render gets by leaving `limit` off.
    let asked: URLSearchParams | undefined;
    server.use(
      http.get(`${BACKEND}/feed/grouped`, ({ request }) => {
        asked = new URL(request.url).searchParams;
        return HttpResponse.json(feed);
      }),
    );
    await callLoader();
    expect(asked?.get("limit")).toBe("3");
    expect(asked?.get("offset") ?? "0").toBe("0");
  });

  it("fetches the grouped feed from the backend", async () => {
    server.use(http.get(`${BACKEND}/feed/grouped`, () => HttpResponse.json(feed)));
    const data = await callLoader();
    expect(data.feed.total).toBe(2);
    expect(data.feed.items[0].film_ref).toBe("the-odyssey-2026");
  });

  it("SSRs the global feed whatever the session is, so / stays anonymous-safe", async () => {
    // The loader never reads a cookie and never calls /me: the swap to a timeline is a client
    // decision (D-12), which is what keeps this document anonymous-safe and free of a hydration
    // mismatch. A request carrying a session must produce the same fetch as one without — and
    // so must one carrying the timeline hint, which only the layout reads (NEU-1468, D-1468.6).
    const paths: string[] = [];
    server.use(
      http.get(`${BACKEND}/feed/grouped`, ({ request }) => {
        paths.push(new URL(request.url).pathname);
        return HttpResponse.json(feed);
      }),
      http.get(`${BACKEND}/me`, () => {
        throw new Error("the / loader must not resolve auth server-side");
      }),
    );
    await callLoader({ headers: { Cookie: "session=abc" } });
    await callLoader({ headers: { Cookie: "session=abc; timeline_hint=1" } });
    expect(paths).toEqual(["/feed/grouped", "/feed/grouped"]);
  });
});

describe("feed route meta", () => {
  it("builds the landing head with the brand-lockup title and canonical link", () => {
    const tags = meta({
      location: { pathname: "/" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ title: "production log — backlotter" });
    expect(tags.some((t) => "name" in t && t.name === "description")).toBe(true);
    expect(tags.some((t) => "tagName" in t && t.tagName === "link" && t.rel === "canonical")).toBe(
      true,
    );
  });
});

/** The home route with the providers the public layout gives it, so the island can resolve
 *  `me` the way it does in the app. */
function renderHome(
  loaderFeed = feed,
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const Stub = createRoutesStub([
    { path: "/", Component: FeedPage, loader: () => ({ feed: loaderFeed }) },
    { path: "/feed", Component: () => <h1>All updates</h1> },
    { path: "/calendar", Component: () => <h1>Calendar</h1> },
    { path: "/login", Component: () => <h1>Log in</h1> },
  ]);
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const GLOBAL_HEADING = "All updates";
const timelineHeading = () => screen.findByRole("heading", { name: "My feed" });

describe("home route — anonymous", () => {
  it("renders the SSR'd global feed, named the way the nav names it", async () => {
    server.use(unauthMeHandler());
    renderHome();

    expect(await screen.findByRole("heading", { name: GLOBAL_HEADING })).toBeInTheDocument();
    // The feed itself is the one the loader already fetched.
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
  });

  /** The only way to `/login` is the header's account menu now (NEU-1407/1410). */
  it("offers no sign-in link of its own", async () => {
    server.use(unauthMeHandler());
    renderHome();

    await screen.findByRole("heading", { name: GLOBAL_HEADING });
    expect(screen.queryByRole("link", { name: /^sign in$/i })).toBeNull();
    expect(screen.queryByText(/see a timeline of the people you follow/i)).toBeNull();
  });

  /** The words the old SEO heading carried, kept as body copy on the same document. */
  it("carries the descriptive standfirst under the heading", async () => {
    server.use(unauthMeHandler());
    renderHome();

    expect(await screen.findByText(/the day's biggest film news and updates/i)).toBeInTheDocument();
  });

  it("shows no loading state while /me is still in flight", async () => {
    // Held open so "still in flight" is a real window to assert inside rather than a race.
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await delay(100);
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
    renderHome();

    // The whole feed is up before the account query lands — the anonymous experience must not
    // regress into a spinner while we work out whether there is anyone to swap it for.
    expect(await screen.findByRole("heading", { name: GLOBAL_HEADING })).toBeInTheDocument();
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/loading your timeline/i)).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("never requests the timeline", async () => {
    let asked = false;
    server.use(
      unauthMeHandler(),
      http.get(`${env.apiBaseUrl}/me/timeline`, () => {
        asked = true;
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 0 });
      }),
    );
    renderHome();
    await screen.findByRole("heading", { name: GLOBAL_HEADING });
    expect(asked).toBe(false);
  });
});

describe("home route — signed in with an unverified address", () => {
  /**
   * The point of NEU-1410: this reader gets the same page an anonymous one gets, and the same
   * page `/feed` gives them. The "Your timeline is not open yet" panel that used to sit here
   * is gone, and nothing replaced it: the offer lives in the account menu and on the locked
   * features, not on the home page (SB-15; NEU-1409 was cancelled).
   */
  it("renders the global feed with nothing added and nothing withheld", async () => {
    server.use(meHandler({ email_verified: false }));
    renderHome();

    expect(await screen.findByRole("heading", { name: GLOBAL_HEADING })).toBeInTheDocument();
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /not open yet/i })).toBeNull();
    expect(screen.queryByText(/access is limited while we build that tier/i)).toBeNull();
  });

  it("does not promote the subscription when billing is on (SB-15)", async () => {
    server.use(meHandler({ email_verified: false }), billingOnPolicy());
    renderHome();

    await screen.findByRole("heading", { name: GLOBAL_HEADING });
    expect(screen.queryByRole("link", { name: /subscribe/i })).toBeNull();
  });

  it("offers no sign-in link either — they are already signed in", async () => {
    server.use(meHandler({ email_verified: false }));
    renderHome();

    await screen.findByRole("heading", { name: GLOBAL_HEADING });
    expect(screen.queryByRole("link", { name: /^sign in$/i })).toBeNull();
  });

  it("does not offer the onboarding the empty timeline offers", async () => {
    // "Cannot follow yet" and "no follows yet" are different states: sending this reader to
    // follow something would only get them refused (FT-4).
    server.use(meHandler({ email_verified: false }));
    renderHome();

    await screen.findByRole("heading", { name: GLOBAL_HEADING });
    expect(screen.queryByText(/your timeline is empty/i)).toBeNull();
    expect(screen.queryByRole("link", { name: /get started/i })).toBeNull();
  });

  it("never requests the timeline it cannot fill", async () => {
    let asked = false;
    server.use(
      meHandler({ email_verified: false }),
      http.get(`${env.apiBaseUrl}/me/timeline`, () => {
        asked = true;
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 0 });
      }),
    );
    renderHome();
    await screen.findByRole("heading", { name: GLOBAL_HEADING });
    expect(asked).toBe(false);
  });
});

describe("home route — signed in with a free account", () => {
  it("renders its timeline, and never asks for an open import it cannot have", async () => {
    const active = activeImportHandler(null);
    server.use(
      meHandler({ entitled: false }),
      active.handler,
      timelineHandler([
        dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
      ]),
    );
    renderHome();

    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "My feed" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: GLOBAL_HEADING })).toBeNull();
    expect(active.calls).toBe(0);
  });
});

describe("home route — the free account banner (FT-25)", () => {
  beforeEach(() => localStorage.clear());

  const BANNER =
    "You are on a free account: 5 follows and a weekly digest. A subscription adds unlimited follows, a daily digest, imports and a calendar feed.";
  const followed = () => [
    dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
  ];

  it("sits above a free account's timeline, with the waitlist while billing is off", async () => {
    server.use(meHandler({ entitled: false }), timelineHandler(followed()));
    renderHome();

    const banner = await screen.findByText(BANNER);
    expect(
      banner.compareDocumentPosition(await screen.findByText("Followed Film")) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Subscribe" })).toBeNull();
  });

  it("offers Subscribe when billing is on", async () => {
    server.use(meHandler({ entitled: false }), timelineHandler(followed()), billingOnPolicy());
    renderHome();

    expect(await screen.findByRole("link", { name: "Subscribe" })).toHaveAttribute(
      "href",
      "/subscribe",
    );
    expect(screen.getByText(BANNER)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Tell me when subscriptions open" })).toBeNull();
  });

  it("goes when dismissed, and stays gone after a reload", async () => {
    server.use(meHandler({ entitled: false }), timelineHandler(followed()));
    const { unmount } = renderHome();

    await screen.findByText(BANNER);
    await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(BANNER)).toBeNull();
    expect(screen.getByText("Followed Film")).toBeInTheDocument();

    unmount();
    renderHome();
    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    expect(screen.queryByText(BANNER)).toBeNull();
  });

  it("is never shown to an entitled account", async () => {
    server.use(meHandler({ entitled: true }), timelineHandler(followed()));
    renderHome();

    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    expect(screen.queryByText(/free account/i)).toBeNull();
  });

  it("is not in the server render, whose timeline is the hinted skeleton", () => {
    const Stub = createRoutesStub([
      { path: "/", Component: FeedPage, HydrateFallback: () => null },
    ]);
    const html = renderToString(
      <QueryClientProvider client={new QueryClient()}>
        <TimelineHintContext value={true}>
          <AuthProvider>
            <Stub initialEntries={["/"]} hydrationData={{ loaderData: { "0": { feed } } }} />
          </AuthProvider>
        </TimelineHintContext>
      </QueryClientProvider>,
    );
    expect(html).toContain("My feed");
    expect(html).not.toMatch(/free account/i);
  });
});

describe("home route — signed in and entitled", () => {
  it("swaps the global feed for the timeline", async () => {
    server.use(
      meHandler({ entitled: true }),
      timelineHandler([
        dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
      ]),
    );
    renderHome();

    // Keyed off a day from the timeline, not the heading: the heading is up during the skeleton
    // too (by design — the page must not jump), and the node holding it is replaced when the
    // days land, so awaiting it hands back an element that is already detached.
    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "My feed" })).toBeInTheDocument();
    // The global feed is gone — its heading and its days with it.
    expect(screen.queryByRole("heading", { name: GLOBAL_HEADING })).toBeNull();
    expect(screen.queryByText("The Odyssey")).toBeNull();
  });

  it("links out to the unfiltered feed", async () => {
    server.use(meHandler({ entitled: true }), timelineHandler([dayItem("followed-film")]));
    renderHome();

    await timelineHeading();
    expect(screen.getByRole("link", { name: /all updates/i })).toHaveAttribute("href", "/feed");
  });

  it("keeps one info button beside the title while loading, with days, and empty (NEU-3086)", async () => {
    server.use(
      meHandler({ entitled: true }),
      http.get(`${env.apiBaseUrl}/me/timeline`, async () => {
        await delay(50);
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 0 });
      }),
    );
    renderHome();

    // Loading: the skeleton has the title row, button included.
    await screen.findByLabelText(/loading your timeline/i);
    expect(screen.getByRole("heading", { name: "My feed" }).nextElementSibling).toBe(
      screen.getByRole("button", { name: UPDATE_SOURCES_LABEL }),
    );
    // Empty.
    await screen.findByText(/your timeline is empty/i);
    expect(screen.getAllByRole("button", { name: UPDATE_SOURCES_LABEL })).toHaveLength(1);
  });

  it("keeps the info button on a timeline with days", async () => {
    server.use(
      meHandler({ entitled: true }),
      timelineHandler([dayItem("followed-film", { film_title: "Followed Film" })]),
    );
    renderHome();

    await screen.findByText("Followed Film");
    const buttons = screen.getAllByRole("button", { name: UPDATE_SOURCES_LABEL });
    expect(buttons).toHaveLength(1);

    // My feed has In the news headings, and its panel names the first entry after them
    // (NEU-3085 D-10: only the film and entity pages say "A linked outlet").
    await userEvent.click(buttons[0]);
    const panel = screen.getByRole("dialog", { name: UPDATE_SOURCES_TITLE });
    expect(within(panel).getAllByRole("term")[0]).toHaveTextContent("In the news");
  });

  it("renders the empty-state card when nothing is followed yet", async () => {
    server.use(meHandler({ entitled: true }), emptyTimelineHandler());
    renderHome();

    await timelineHeading();
    expect(await screen.findByText(/your timeline is empty/i)).toBeInTheDocument();
    // The two real actions, then the way out (IO-14). Nothing leads back into `/welcome`.
    expect(screen.getByRole("link", { name: "Import a watchlist" })).toHaveAttribute(
      "href",
      "/me/import",
    );
    expect(screen.getByRole("link", { name: "Find people to follow" })).toHaveAttribute(
      "href",
      "/me/follows",
    );
    expect(screen.getByRole("link", { name: /browse all updates/i })).toHaveAttribute(
      "href",
      "/feed",
    );
    expect(screen.queryByRole("link", { name: /get started/i })).toBeNull();
    // An empty timeline is never an empty page, and never the locked panel.
    expect(screen.queryByRole("heading", { name: /not open yet/i })).toBeNull();
    // No groups, so no trust note: the empty-state card carries its own copy.
    expect(screen.queryByText(/TMDB/)).toBeNull();
  });

  it("prints no help paragraph under the heading (D-7): the trust notes do its job", async () => {
    server.use(
      meHandler({ entitled: true }),
      timelineHandler([dayItem("followed-film", { film_title: "Followed Film" })]),
    );
    renderHome();

    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    expect(screen.queryByText(/lead with what the trades|no outlet has reported/i)).toBeNull();
    expect(screen.queryByText(/not yet reported/i)).toBeNull();
  });

  /** One news-backed film a day — so every day lands in the same section, and a test asserting
   *  on paging is not also asserting on sections — on each of `days`, newest first. */
  function filmPerDay(days: string[]) {
    return days.map((day, n) =>
      dayItem(`film-${n}`, { day, film_title: `Film ${n}`, news_backed: true }),
    );
  }

  /** The `/me/timeline` paging the page asked for, as `[limit, offset]` pairs in order. */
  function recordTimelineAsks(items: FeedDayItem[]) {
    const asked: [string | null, string | null][] = [];
    server.use(
      timelineHandler(items, undefined, (params) =>
        asked.push([params.get("limit"), params.get("offset")]),
      ),
    );
    return asked;
  }

  const shownDays = () =>
    [...document.querySelectorAll("main section time")].map((t) => t.getAttribute("datetime"));

  it("pages three days at a time, with no day repeated or skipped (NEU-3075)", async () => {
    const days = ["2026-06-23", "2026-06-22", "2026-06-21", "2026-06-20", "2026-06-19"];
    server.use(meHandler({ entitled: true }));
    const asked = recordTimelineAsks(filmPerDay(days));
    renderHome();

    await timelineHeading();
    // Two round trips behind it, so the default 1s is tight.
    expect(await screen.findByText("Film 2", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByText("Film 3")).toBeNull();

    await userEvent.click(await screen.findByRole("button", { name: /view more/i }));
    expect(await screen.findByText("Film 4", {}, { timeout: 3000 })).toBeInTheDocument();

    expect(asked).toEqual([
      ["3", "0"],
      ["3", "3"],
    ]);
    expect(shownDays()).toEqual(days);
    expect(screen.queryByRole("button", { name: /view more/i })).toBeNull();
  });

  it("reaches older days when the newest ones hold nothing for this reader", async () => {
    // The endpoint counts only days with something this reader follows, so a first page can be
    // weeks old and far apart. `offset` counts days on screen, never calendar days, so the next
    // page carries on from the last of them.
    const days = ["2026-05-30", "2026-05-11", "2026-04-02", "2026-03-15"];
    server.use(meHandler({ entitled: true }));
    const asked = recordTimelineAsks(filmPerDay(days));
    renderHome();

    expect(await screen.findByText("Film 2", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(shownDays()).toEqual(days.slice(0, 3));

    await userEvent.click(await screen.findByRole("button", { name: /view more/i }));
    expect(await screen.findByText("Film 3", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(asked.at(-1)).toEqual(["3", "3"]);
    expect(shownDays()).toEqual(days);
  });

  it("shows a skeleton in the content area until the first page lands", async () => {
    server.use(
      meHandler({ entitled: true }),
      http.get(`${env.apiBaseUrl}/me/timeline`, async () => {
        // Held open so the skeleton is observable rather than a race the assertion may lose.
        await delay(50);
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 0 });
      }),
    );
    renderHome();

    // The heading is already up while the days load, so the page does not jump when they land.
    expect(await screen.findByLabelText(/loading your timeline/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "My feed" })).toBeInTheDocument();
    // The skeleton carries no help paragraph either (D-7).
    expect(screen.queryByText(/not yet reported|no outlet has reported/i)).toBeNull();
    await waitFor(() => expect(screen.queryByLabelText(/loading your timeline/i)).toBeNull());
  });
});

/**
 * The timeline hint (NEU-1468): a reader whose account last resolved verified gets the "My feed"
 * skeleton from the first paint instead of "All updates". These stubs mount no public layout, so
 * the hint is read from the browser's cookie jar — the same answer the layout's loader gives.
 */
describe("home route — with the timeline hint", () => {
  /** `/me` held open for a real window, so "before it answers" is assertable, not a race. */
  function slowMe(answer: "entitled" | "unverified" | "anonymous") {
    return http.get(`${env.apiBaseUrl}/me`, async () => {
      await delay(100);
      if (answer === "anonymous") {
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }
      return HttpResponse.json({
        id: "u1",
        email: "a@b.com",
        display_name: "Test User",
        is_admin: false,
        email_verified: answer === "entitled",
        entitled: answer === "entitled",
        created_at: new Date().toISOString(),
        csrf_token: "test-csrf",
      });
    });
  }

  const hint = () => writeTimelineHint({ email_verified: true } as AuthedUser);

  /** Records whether the global feed's heading is *ever* put in the document, not just whether
   *  it is there at the moments the test happens to look. */
  function watchForGlobalHeading() {
    let seen = false;
    const check = () => {
      seen ||= [...document.querySelectorAll("h1")].some((h) => h.textContent === GLOBAL_HEADING);
    };
    const observer = new MutationObserver(check);
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    return {
      seen: () => {
        check();
        return seen;
      },
      stop: () => observer.disconnect(),
    };
  }

  it("shows the timeline skeleton before /me answers, then the timeline, never the global feed", async () => {
    hint();
    server.use(
      slowMe("entitled"),
      timelineHandler([
        dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
      ]),
    );
    const watch = watchForGlobalHeading();
    renderHome();

    // Inside `/me`'s hold: the stub's loader settles in microtasks, the account in 100ms.
    expect(await screen.findByLabelText(/loading your timeline/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "My feed" })).toBeInTheDocument();

    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    expect(watch.seen()).toBe(false);
    watch.stop();
  });

  it("keeps the same skeleton when the account lands, rather than remounting it", async () => {
    // The hinted skeleton and the timeline's own pending skeleton are one element, so the
    // hand-over from prediction to answer is invisible — not even a restarted pulse.
    let timelineAsked = false;
    hint();
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await delay(50);
        return HttpResponse.json({
          id: "u1",
          email: "a@b.com",
          display_name: "Test User",
          is_admin: false,
          email_verified: true,
          entitled: true,
          created_at: new Date().toISOString(),
          csrf_token: "test-csrf",
        });
      }),
      http.get(`${env.apiBaseUrl}/me/timeline`, async () => {
        timelineAsked = true;
        await delay(200);
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 0 });
      }),
    );
    renderHome();

    const skeleton = await screen.findByLabelText(/loading your timeline/i);
    // Only a `ready` page asks for the timeline, so this is past the account's answer.
    await waitFor(() => expect(timelineAsked).toBe(true));
    expect(skeleton.isConnected).toBe(true);
  });

  it("falls back from the skeleton to the SSR'd feed when /me answers 401, quietly", async () => {
    let asked = false;
    hint();
    server.use(
      slowMe("anonymous"),
      http.get(`${env.apiBaseUrl}/me/timeline`, () => {
        asked = true;
        return HttpResponse.json({ items: [], total: 0, limit: 10, offset: 0 });
      }),
    );
    renderHome();

    expect(await screen.findByLabelText(/loading your timeline/i)).toBeInTheDocument();

    expect(await screen.findByRole("heading", { name: GLOBAL_HEADING })).toBeInTheDocument();
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/loading your timeline/i)).toBeNull();
    expect(screen.queryByText(/couldn.t load your timeline/i)).toBeNull();
    expect(asked).toBe(false);
  });

  it("renders the global feed for an unverified answer, and drops the hint", async () => {
    hint();
    server.use(slowMe("unverified"));
    renderHome();

    expect(await screen.findByRole("heading", { name: GLOBAL_HEADING })).toBeInTheDocument();
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
    expect(readTimelineHint(document.cookie)).toBe(false);
  });

  it("shows the skeleton over a stale cached null while the refetch is in flight", async () => {
    // The landing after `/login`: the public layout's client last saw this tab signed out, and
    // `refetchOnMount: "always"` is re-reading it. The cached `null` used to paint first.
    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false, refetchOnMount: "always" } },
    });
    qc.setQueryData(["me"], null);
    hint();
    server.use(slowMe("entitled"), emptyTimelineHandler());
    renderHome(feed, qc);

    expect(await screen.findByLabelText(/loading your timeline/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: GLOBAL_HEADING })).toBeNull();
  });
});

/** A control the real page does not carry — the account menu lives in the header, outside this
 *  route — so the cache behaviour around signing out can be driven from within the page under
 *  test rather than by reaching into the QueryClient. */
function LogOutControl() {
  const { logout } = useAuth();
  return (
    <button type="button" onClick={() => void logout()}>
      Log out
    </button>
  );
}

/** Likewise for a follow: the buttons live on film pages, but what a follow does to *this*
 *  page's cache is this page's business. */
function FollowControl() {
  const toggle = useToggleFollow();
  return (
    <button
      type="button"
      onClick={() =>
        toggle.mutate({
          target: { entityType: "person", entityId: "505710", label: "Zendaya" },
          following: false,
        })
      }
    >
      Follow someone
    </button>
  );
}

function renderHomeWith(extra: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    {
      path: "/",
      loader: () => ({ feed }),
      // The island rather than the route module: what these two assert is cache behaviour
      // around the swap, and the route adds only a loader the stub is already standing in for.
      Component: () => (
        <>
          <TimelineOrFeed feed={feed} />
          {extra}
        </>
      ),
    },
    { path: "/feed", Component: () => <h1>All updates</h1> },
    { path: "/calendar", Component: () => <h1>Calendar</h1> },
    { path: "/login", Component: () => <h1>Log in</h1> },
  ]);
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("home route — an import waiting on its review list (NEU-1452)", () => {
  it("says so above the timeline, with the way back to the list", async () => {
    server.use(
      meHandler({ entitled: true }),
      timelineHandler([
        dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
      ]),
      activeImportHandler(makeImportJob({ status: "awaiting_review" })).handler,
    );
    renderHome();

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent(/waiting for you to review its list/i);
    expect(notice).toHaveTextContent(/nothing is followed until you confirm it/i);
    // The import page, which restores the open import whichever page started it (IO-15).
    expect(screen.getByRole("link", { name: /review the list/i })).toHaveAttribute(
      "href",
      "/me/import",
    );
    expect(screen.getByText("Followed Film")).toBeInTheDocument();
  });

  it("says so on an empty timeline too, where the import looks like it did nothing", async () => {
    server.use(
      meHandler({ entitled: true }),
      emptyTimelineHandler(),
      activeImportHandler(makeImportJob({ status: "awaiting_review" })).handler,
    );
    renderHome();

    expect(await screen.findByRole("link", { name: /review the list/i })).toBeInTheDocument();
    expect(screen.getByText(/your timeline is empty/i)).toBeInTheDocument();
  });

  it.each([
    ["a running import", makeImportJob({ status: "running" })],
    ["no open import", null],
  ] as const)("shows nothing for %s, and the feed as before", async (_, answer) => {
    const active = activeImportHandler(answer);
    server.use(
      meHandler({ entitled: true }),
      timelineHandler([
        dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
      ]),
      active.handler,
    );
    renderHome();

    expect(await screen.findByText("Followed Film")).toBeInTheDocument();
    await waitFor(() => expect(active.calls).toBeGreaterThan(0));
    expect(screen.queryByRole("link", { name: /review the list/i })).toBeNull();
    expect(screen.queryByText(/waiting for you to review/i)).toBeNull();
  });
});

describe("home route — the timeline could not be read", () => {
  it("says so rather than showing the onboarding card", async () => {
    // An error is not `total === 0`. Falling through to the empty state would tell an entitled
    // reader to go and follow things they may already follow.
    server.use(
      meHandler({ entitled: true }),
      http.get(`${env.apiBaseUrl}/me/timeline`, () =>
        HttpResponse.json({ detail: "server_error" }, { status: 500 }),
      ),
    );
    renderHome();

    expect(await screen.findByText(/couldn't load your timeline/i)).toBeInTheDocument();
    expect(screen.queryByText(/your timeline is empty/i)).toBeNull();
    expect(screen.getByRole("link", { name: /browse all updates/i })).toHaveAttribute(
      "href",
      "/feed",
    );
  });
});

describe("home route — cache behaviour around the swap", () => {
  it("falls back to the SSR'd feed on logout, with no round trip for it", async () => {
    let feedFetches = 0;
    server.use(
      meHandler({ entitled: true }),
      timelineHandler([
        dayItem("followed-film", { film_title: "Followed Film", news_backed: true }),
      ]),
      http.post(`${env.apiBaseUrl}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
      http.get(`${env.apiBaseUrl}/feed/grouped`, () => {
        feedFetches += 1;
        return HttpResponse.json(feed);
      }),
    );
    renderHomeWith(<LogOutControl />);

    await screen.findByText("Followed Film");
    await userEvent.click(screen.getByRole("button", { name: /log out/i }));

    // Back to the global feed the loader already handed us — the data never left `loaderData`,
    // so re-rendering it costs nothing.
    expect(await screen.findByRole("heading", { name: GLOBAL_HEADING })).toBeInTheDocument();
    expect(screen.getByText(/June 23, 2026/)).toBeInTheDocument();
    expect(feedFetches).toBe(0);
    // And the previous reader's timeline is gone, not merely stale.
    expect(screen.queryByText("Followed Film")).toBeNull();
  });

  it("refreshes the timeline when a follow lands", async () => {
    let timelineFetches = 0;
    server.use(
      meHandler({ entitled: true }),
      http.get(`${env.apiBaseUrl}/me/timeline`, () => {
        timelineFetches += 1;
        return HttpResponse.json({
          items: [dayItem("followed-film", { film_title: "Followed Film", news_backed: true })],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }),
      http.post(`${env.apiBaseUrl}/me/follows`, () =>
        HttpResponse.json(
          {
            entity_type: "person",
            entity_id: "505710",
            source: "manual",
            created_at: "2026-06-23T12:00:00Z",
          },
          { status: 201 },
        ),
      ),
      http.get(`${env.apiBaseUrl}/me/follows`, () => HttpResponse.json({ items: [] })),
    );
    renderHomeWith(<FollowControl />);

    await screen.findByText("Followed Film");
    const before = timelineFetches;

    await userEvent.click(screen.getByRole("button", { name: /follow someone/i }));

    // The timeline is the feed filtered by exactly this list, so a new follow has to re-read it.
    await waitFor(() => expect(timelineFetches).toBeGreaterThan(before));
  });
});
