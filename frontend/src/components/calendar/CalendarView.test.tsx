import { createRoutesStub, useLocation, useNavigate, useParams } from "react-router";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { delay, http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { server } from "@/test/msw/server";
import { env } from "@/env";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import {
  emptyMyFilmsCalendarHandler,
  failingMyFilmsCalendarHandler,
  lockedMyFilmsCalendarHandler,
  myFilmsCalendarHandler,
  publicCalendarHandler,
} from "@/test/msw/calendar";
import type { AuthedUser, CalendarItem, CalendarResponse } from "@/api/types";
import { AuthProvider, useAuth } from "@/components/AuthContext";
import { CalendarView } from "@/components/calendar/CalendarView";
import { parseCalendarPath, type CalendarKind } from "@/lib/calendar";
import { writeTimelineHint } from "@/lib/timeline-hint";

const base = env.apiBaseUrl;

afterEach(() => vi.restoreAllMocks());

/** The `credentials` mode of every `/me/calendar` fetch, read off the `fetch` call itself: MSW 3
 *  re-parses a Node `fetch` off the socket, and the request a handler sees always says
 *  `same-origin`. The spy passes through, so the handlers still answer. */
function spyOnMyFilmsCredentials() {
  const fetchSpy = vi.spyOn(globalThis, "fetch");
  return () =>
    fetchSpy.mock.calls
      .filter(([input]) => String(input).includes("/me/calendar"))
      .map(([, init]) => init?.credentials);
}

function item(overrides: Partial<CalendarItem> & { film_ref: string }): CalendarItem {
  return {
    film_title: overrides.film_ref,
    release_year: 2026,
    poster_path: null,
    release_date: "2026-07-04",
    release_type: "wide",
    director: null,
    stars: [],
    genres: [],
    ...overrides,
  };
}

/** The SSR'd all-releases calendar the loader hands the island. Titles are deliberately unlike
 *  the My films fixture's, so a `getByText` says which panel it found. */
const publicCalendar: CalendarResponse = {
  items: [
    item({ film_ref: "public-odyssey", film_title: "Public Odyssey", release_date: "2026-07-04" }),
    item({ film_ref: "public-avatar", film_title: "Public Avatar", release_date: "2026-07-11" }),
  ],
  total: 2,
  limit: 20,
  offset: 0,
};

/** The loader's first page when there is a second one: one date of two, so the all-releases
 *  tab has a "View more" of its own to page and then lose or keep across a switch. */
const pagedPublicCalendar: CalendarResponse = {
  items: [publicCalendar.items[0]],
  total: 2,
  limit: 20,
  offset: 0,
};

const myFilmsItems = [
  item({ film_ref: "mine-dune", film_title: "Mine Dune", release_date: "2026-08-01" }),
  item({
    film_ref: "mine-sinners",
    film_title: "Mine Sinners",
    release_date: "2026-09-05",
    release_type: "limited",
  }),
];

/** 21 dates — one more than `DATES_PER_PAGE` — so "View more" is real arithmetic over the page
 *  size the app actually asks for, rather than a fixture backend that under-fills a page. */
const twentyOneDates = Array.from({ length: 21 }, (_, n) =>
  item({
    film_ref: `mine-${n}`,
    film_title: `Mine Film ${n}`,
    release_date: `2026-07-${String(n + 1).padStart(2, "0")}`,
  }),
);

/** The account state the page decides on, rendered so a test can wait for it. Without it,
 *  "there is no tab strip" is true before `/me` has answered as well as after, and every
 *  assertion about the un-tabbed page passes for the wrong reason. */
function AuthProbe() {
  const { user, loading } = useAuth();
  if (loading) return <p>account loading</p>;
  if (!user) return <p>account anonymous</p>;
  return <p>account {user.entitled ? "entitled" : "locked"}</p>;
}

const accountResolvedAs = (state: "anonymous" | "locked" | "entitled") =>
  screen.findByText(`account ${state}`);

/** The calendar route as the app mounts it: one `calendar/*` element across all four addresses,
 *  reading its view from the splat, with `calendar` standing in for what the loader fetched for
 *  the address the page was entered at (`seededKind`). It also echoes the URL and offers a Back,
 *  so a test can assert where a link or a redirect left the reader. */
function CalendarAt({
  calendar,
  seededKind,
}: {
  calendar: CalendarResponse;
  seededKind: CalendarKind;
}) {
  const params = useParams();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const address = parseCalendarPath(params["*"]);
  return (
    <main>
      <h1>Calendar</h1>
      <AuthProbe />
      <p data-testid="location">{pathname}</p>
      <button type="button" onClick={() => void navigate(-1)}>
        Back
      </button>
      {address && <CalendarView address={address} seededKind={seededKind} calendar={calendar} />}
    </main>
  );
}

/** A calendar address with the providers the public layout gives it, so the island can resolve
 *  `me` the way it does in the app. `/elsewhere` sits before it in the history, so a test can
 *  tell a pushed entry from a replaced one. */
function renderCalendar(calendar: CalendarResponse = publicCalendar, path = "/calendar") {
  const seededKind = parseCalendarPath(path.replace(/^\/calendar\/?/, ""))!.kind;
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    {
      path: "/calendar/*",
      Component: () => <CalendarAt calendar={calendar} seededKind={seededKind} />,
    },
    { path: "/elsewhere", Component: () => <h1>Elsewhere</h1> },
    { path: "/film/:slug", Component: () => null },
    { path: "/me/import", Component: () => <h1>Import a watchlist</h1> },
  ]);
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/elsewhere", path]} initialIndex={1} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

/** Where the reader is now. */
const currentPath = () => screen.getByTestId("location").textContent;
const goBack = () => userEvent.click(screen.getByRole("button", { name: "Back" }));

/** What the nav sends an entitled reader to (D-1544.1). */
const MY_FILMS = "/calendar/my-films";

const tabStrip = () => screen.queryByRole("tablist", { name: "Calendar view" });
const myFilmsTab = () => screen.getByRole("tab", { name: "My films" });
const allReleasesTab = () => screen.getByRole("tab", { name: "All releases" });

/** A `/me/calendar` handler that counts what was asked for, so a test can prove how many
 *  requests a switch cost and at which offsets. Pages by date over the fixture, as
 *  `myFilmsCalendarHandler` does — spelled out here because the record is the point. */
function countingMyFilmsCalendar(items: CalendarItem[]) {
  const calls: {
    kind: string | null;
    limit: string | null;
    offset: string | null;
  }[] = [];
  const dates = [...new Set(items.map((i) => i.release_date))];
  const handler = http.get(`${base}/me/calendar`, ({ request }) => {
    const url = new URL(request.url);
    const limit = Number(url.searchParams.get("limit") ?? 20);
    const offset = Number(url.searchParams.get("offset") ?? 0);
    calls.push({
      kind: url.searchParams.get("kind"),
      limit: url.searchParams.get("limit"),
      offset: url.searchParams.get("offset"),
    });
    const page = dates.slice(offset, offset + limit);
    return HttpResponse.json({
      items: items.filter((i) => page.includes(i.release_date)),
      total: dates.length,
      limit,
      offset,
    } satisfies CalendarResponse);
  });
  return { calls, handler };
}

describe("calendar view — no tabs for anyone without a grant", () => {
  it("renders the SSR'd calendar alone for an anonymous visitor, and asks for no films calendar", async () => {
    let asked = false;
    server.use(
      unauthMeHandler(),
      http.get(`${base}/me/calendar`, () => {
        asked = true;
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
    renderCalendar();

    expect(await screen.findByText("Public Odyssey")).toBeVisible();
    // Waited for the account to have landed, so "no tab strip" is a decision and not a race.
    await accountResolvedAs("anonymous");
    expect(tabStrip()).toBeNull();
    expect(asked).toBe(false);
  });

  it("renders the same page for a signed-in reader without a grant — not a locked or disabled tab", async () => {
    // The 403 handler is installed *and* counted: registering it alone would let a stray
    // request pass as a silent forbidden rather than trip MSW's unhandled-request guard, and
    // the point of this test is that the request is never made at all.
    let asked = false;
    const locked = lockedMyFilmsCalendarHandler();
    server.use(
      meHandler({ entitled: false }),
      http.get(`${base}/me/calendar`, (info) => {
        asked = true;
        return (locked as unknown as { resolver: (i: typeof info) => Response }).resolver(info);
      }),
    );
    renderCalendar();

    expect(await screen.findByText("Public Odyssey")).toBeVisible();
    await accountResolvedAs("locked");
    expect(tabStrip()).toBeNull();
    expect(screen.queryByRole("tab")).toBeNull();
    expect(screen.queryByText(/none of the films you follow/i)).toBeNull();
    expect(asked).toBe(false);
  });
});

describe("calendar view — entitled", () => {
  it("opens on the reader's films, with the all-releases panel mounted and hidden", async () => {
    server.use(meHandler({ entitled: true }), myFilmsCalendarHandler(myFilmsItems));
    const { container } = renderCalendar(publicCalendar, MY_FILMS);

    expect(await screen.findByText("Mine Dune")).toBeVisible();
    expect(screen.getByText("Mine Sinners")).toBeVisible();
    expect(tabStrip()).toBeInTheDocument();
    expect(myFilmsTab()).toHaveAttribute("aria-selected", "true");
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "false");

    // The public calendar is still in the document, holding the loader's rows, but hidden.
    const panels = container.querySelectorAll('[role="tabpanel"]');
    expect(panels).toHaveLength(2);
    expect(panels[1]).toHaveAttribute("hidden");
    expect(screen.getByText("Public Odyssey")).not.toBeVisible();
  });

  it("wires each tab to its own panel", async () => {
    server.use(meHandler({ entitled: true }), myFilmsCalendarHandler(myFilmsItems));
    const { container } = renderCalendar(publicCalendar, MY_FILMS);

    await screen.findByText("Mine Dune");
    for (const tab of [myFilmsTab(), allReleasesTab()]) {
      const panelId = tab.getAttribute("aria-controls");
      const panel = container.querySelector(`#${CSS.escape(panelId!)}`);
      expect(panel).toHaveAttribute("role", "tabpanel");
      expect(panel).toHaveAttribute("aria-labelledby", tab.id);
    }
  });

  it("switches to the loader's rows without refetching the public calendar", async () => {
    let publicCalls = 0;
    server.use(
      meHandler({ entitled: true }),
      myFilmsCalendarHandler(myFilmsItems),
      http.get(`${base}/calendar`, () => {
        publicCalls += 1;
        return HttpResponse.json(publicCalendar);
      }),
    );
    renderCalendar(publicCalendar, MY_FILMS);

    await screen.findByText("Mine Dune");
    await userEvent.click(allReleasesTab());

    expect(screen.getByText("Public Odyssey")).toBeVisible();
    expect(screen.getByText("Mine Dune")).not.toBeVisible();
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "true");
    expect(publicCalls).toBe(0);
  });

  it("keeps all-releases paging across a tab switch, and pays for that page once", async () => {
    // The other half of D-1412.2, and the half a "no request on switch" assertion cannot reach:
    // the panel is never fetched on mount, so only a page the reader asked for proves it was
    // not remounted underneath them.
    let publicCalls = 0;
    server.use(
      meHandler({ entitled: true }),
      myFilmsCalendarHandler(myFilmsItems),
      http.get(`${base}/calendar`, () => {
        publicCalls += 1;
        return HttpResponse.json({
          items: [publicCalendar.items[1]],
          total: 2,
          limit: 20,
          offset: 1,
        } satisfies CalendarResponse);
      }),
    );
    renderCalendar(pagedPublicCalendar, MY_FILMS);

    await screen.findByText("Mine Dune");
    await userEvent.click(allReleasesTab());
    await userEvent.click(screen.getByRole("button", { name: /view more/i }));
    expect(await screen.findByText("Public Avatar")).toBeVisible();

    await userEvent.click(myFilmsTab());
    await userEvent.click(allReleasesTab());

    expect(screen.getByText("Public Avatar")).toBeVisible();
    expect(publicCalls).toBe(1);
  });

  it("pages My films by date, from the count of dates already on screen", async () => {
    let captured: Request | undefined;
    const credentials = spyOnMyFilmsCredentials();
    server.use(
      meHandler({ entitled: true }),
      http.get(`${base}/me/calendar`, (info) => {
        captured = info.request;
        const url = new URL(info.request.url);
        const offset = Number(url.searchParams.get("offset") ?? 0);
        const limit = Number(url.searchParams.get("limit") ?? 20);
        return HttpResponse.json({
          items: twentyOneDates.slice(offset, offset + limit),
          total: twentyOneDates.length,
          limit,
          offset,
        } satisfies CalendarResponse);
      }),
    );
    renderCalendar(publicCalendar, MY_FILMS);

    expect(await screen.findByText("Mine Film 0", {}, { timeout: 3000 })).toBeVisible();
    expect(screen.queryByText("Mine Film 20")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: /view more/i }));

    expect(await screen.findByText("Mine Film 20", {}, { timeout: 3000 })).toBeVisible();
    // Cookie-authed, like every other `/me/*` read — and asked for by date, not by film row.
    expect(credentials()).toEqual(["include", "include"]);
    expect(new URL(captured!.url).searchParams.get("offset")).toBe("20");
  });

  it("keeps paging progress across a tab switch, and pays for each page once", async () => {
    const counted = countingMyFilmsCalendar(twentyOneDates);
    const credentials = spyOnMyFilmsCredentials();
    server.use(meHandler({ entitled: true }), counted.handler);
    renderCalendar(publicCalendar, MY_FILMS);

    await screen.findByText("Mine Film 0", {}, { timeout: 3000 });
    await userEvent.click(screen.getByRole("button", { name: /view more/i }));
    await screen.findByText("Mine Film 20", {}, { timeout: 3000 });

    await userEvent.click(allReleasesTab());
    expect(screen.getByText("Public Odyssey")).toBeVisible();
    await userEvent.click(myFilmsTab());

    // Both pages are still on screen, and nothing was fetched a second time to get them back.
    expect(screen.getByText("Mine Film 20")).toBeVisible();
    expect(counted.calls.map((c) => c.offset)).toEqual(["0", "20"]);
    expect(counted.calls.every((c) => c.limit === "20")).toBe(true);
    expect(credentials()).toEqual(["include", "include"]);
  });
});

describe("calendar view — the three My films states", () => {
  it("reads no dated follows as empty, and offers the other tab and an import", async () => {
    server.use(meHandler({ entitled: true }), emptyMyFilmsCalendarHandler());
    renderCalendar(publicCalendar, MY_FILMS);

    expect(
      await screen.findByText(/none of the films you follow has a theatrical date yet/i),
    ).toBeVisible();
    expect(screen.queryByText(/couldn't load your films calendar/i)).toBeNull();
    // In place of "Get started" (IO-14), with the hint worded to match (IO-13).
    expect(screen.getByRole("link", { name: "Import a watchlist" })).toHaveAttribute(
      "href",
      "/me/import",
    );
    expect(screen.getByText(/or import a watchlist to fill this in/i)).toBeVisible();

    // A link to the same kind under All releases: the other calendar is at another address.
    const browse = screen.getByRole("link", { name: /browse all releases/i });
    expect(browse).toHaveAttribute("href", "/calendar");
    await userEvent.click(browse);
    expect(currentPath()).toBe("/calendar");
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Public Odyssey")).toBeVisible();
  });

  it("reads a failed load as unavailable, without the onboarding link", async () => {
    server.use(meHandler({ entitled: true }), failingMyFilmsCalendarHandler());
    renderCalendar(publicCalendar, MY_FILMS);

    expect(await screen.findByText(/couldn't load your films calendar/i)).toBeVisible();
    expect(screen.queryByText(/none of the films you follow/i)).toBeNull();
    expect(screen.queryByRole("link", { name: /get started/i })).toBeNull();

    const browse = screen.getByRole("link", { name: /browse all releases/i });
    expect(browse).toHaveAttribute("href", "/calendar");
    await userEvent.click(browse);
    expect(currentPath()).toBe("/calendar");
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Public Odyssey")).toBeVisible();
  });

  it("drops the tabs and the address when the grant lapsed mid-session, showing no error copy on the way", async () => {
    let meCalls = 0;
    server.use(
      http.get(`${base}/me`, () => {
        meCalls += 1;
        return HttpResponse.json({
          id: "u1",
          email: "a@b.com",
          display_name: "Test User",
          is_admin: false,
          email_verified: true,
          // The cached account said entitled; the re-read the 403 provokes says otherwise.
          entitled: meCalls === 1,
          created_at: new Date().toISOString(),
          csrf_token: "test-csrf",
        });
      }),
      lockedMyFilmsCalendarHandler(),
    );
    renderCalendar(publicCalendar, MY_FILMS);

    // The tabs are up first, on the cached grant — then the 403 provokes the re-read that
    // takes them away again.
    await accountResolvedAs("entitled");
    expect(tabStrip()).toBeInTheDocument();

    await accountResolvedAs("locked");
    await waitFor(() => expect(tabStrip()).toBeNull());
    // Replaced onto the public twin, so the URL no longer names a view the reader lost
    // (D-1544.2).
    await waitFor(() => expect(currentPath()).toBe("/calendar"));
    expect(screen.getByText("Public Odyssey")).toBeVisible();
    expect(screen.queryByText(/couldn't load your films calendar/i)).toBeNull();
    expect(screen.queryByText(/none of the films you follow/i)).toBeNull();
    expect(meCalls).toBeGreaterThan(1);
  });
});

const kindControl = () => screen.queryByRole("radiogroup", { name: "Calendar kind" });
const inTheaters = () => screen.getByRole("radio", { name: "In theaters" });
const atHome = () => screen.getByRole("radio", { name: "At home" });

/** The At home rows the browser fetches. Titles unlike every other fixture's, so a
 *  `getByText` says which panel it found. */
const publicHomeItems = [
  item({
    film_ref: "home-heat",
    film_title: "Home Heat",
    release_date: "2026-08-15",
    release_type: "digital",
  }),
];

/** A `/calendar` handler that records the `kind` of every request, so a test can prove which
 *  fetches a switch cost. Pages over the fixture by kind, as `publicCalendarHandler` does. */
function countingPublicCalendar(items: CalendarItem[]) {
  const calls: { kind: string | null; offset: string | null }[] = [];
  const paged = publicCalendarHandler(items);
  const handler = http.get(`${base}/calendar`, (info) => {
    const url = new URL(info.request.url);
    calls.push({ kind: url.searchParams.get("kind"), offset: url.searchParams.get("offset") });
    return (paged as unknown as { resolver: (i: typeof info) => Response }).resolver(info);
  });
  return { calls, handler };
}

describe("calendar view — the calendar kind (NEU-1542)", () => {
  it.each([
    ["an anonymous visitor", () => unauthMeHandler(), "anonymous"],
    ["a reader without a grant", () => meHandler({ entitled: false }), "locked"],
  ] as const)("renders the kind control for %s, opening on In theaters", async (_, me, state) => {
    server.use(me());
    renderCalendar();

    await accountResolvedAs(state);
    expect(kindControl()).toBeInTheDocument();
    expect(inTheaters()).toHaveAttribute("aria-checked", "true");
    expect(atHome()).toHaveAttribute("aria-checked", "false");
    expect(screen.getByText("Public Odyssey")).toBeVisible();
  });

  it("renders the kind control below the tab strip for an entitled reader", async () => {
    server.use(meHandler({ entitled: true }), myFilmsCalendarHandler(myFilmsItems));
    renderCalendar(publicCalendar, MY_FILMS);

    await screen.findByText("Mine Dune");
    expect(kindControl()).toBeInTheDocument();
    expect(inTheaters()).toHaveAttribute("aria-checked", "true");
    // Document order: the tabs, then the kind control.
    expect(
      tabStrip()!.compareDocumentPosition(kindControl()!) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("fetches At home once, renders it without a bucket heading, and switches back for free", async () => {
    const counted = countingPublicCalendar(publicHomeItems);
    server.use(unauthMeHandler(), counted.handler);
    const { container } = renderCalendar();
    await accountResolvedAs("anonymous");
    expect(counted.calls).toEqual([]);

    await userEvent.click(atHome());

    expect(await screen.findByText("Home Heat")).toBeVisible();
    expect(screen.getByText("Public Odyssey")).not.toBeVisible();
    expect(screen.queryByText("Digital")).toBeNull();
    for (const heading of container.querySelectorAll("h5")) expect(heading).not.toBeVisible();

    await userEvent.click(inTheaters());
    expect(screen.getByText("Public Odyssey")).toBeVisible();
    expect(screen.getByText("Home Heat")).not.toBeVisible();
    await userEvent.click(atHome());
    expect(screen.getByText("Home Heat")).toBeVisible();

    // One request, for page one of At home; the server-rendered theatrical page cost nothing.
    expect(counted.calls).toEqual([{ kind: "home", offset: "0" }]);
  });

  it("keeps the kind across a tab switch, and asks My films for that kind", async () => {
    const homeMine = item({
      film_ref: "mine-home",
      film_title: "Mine At Home",
      release_date: "2026-10-01",
      release_type: "digital",
    });
    const kinds: (string | null)[] = [];
    const paged = myFilmsCalendarHandler([...myFilmsItems, homeMine]);
    server.use(
      meHandler({ entitled: true }),
      publicCalendarHandler(publicHomeItems),
      http.get(`${base}/me/calendar`, (info) => {
        kinds.push(new URL(info.request.url).searchParams.get("kind"));
        return (paged as unknown as { resolver: (i: typeof info) => Response }).resolver(info);
      }),
    );
    renderCalendar(publicCalendar, MY_FILMS);
    await screen.findByText("Mine Dune");

    await userEvent.click(atHome());
    expect(await screen.findByText("Mine At Home")).toBeVisible();
    expect(screen.getByText("Mine Dune")).not.toBeVisible();

    await userEvent.click(allReleasesTab());
    expect(atHome()).toHaveAttribute("aria-checked", "true");
    expect(await screen.findByText("Home Heat")).toBeVisible();

    await userEvent.click(myFilmsTab());
    expect(screen.getByText("Mine At Home")).toBeVisible();
    expect(kinds).toEqual(["theatrical", "home"]);
  });

  it("keeps a kind's paging progress across a round trip through the other kind", async () => {
    const counted = countingMyFilmsCalendar(twentyOneDates);
    server.use(meHandler({ entitled: true }), counted.handler, publicCalendarHandler([]));
    renderCalendar(publicCalendar, MY_FILMS);

    await screen.findByText("Mine Film 0", {}, { timeout: 3000 });
    await userEvent.click(screen.getByRole("button", { name: /view more/i }));
    await screen.findByText("Mine Film 20", {}, { timeout: 3000 });

    await userEvent.click(atHome());
    expect(screen.getByText("Mine Film 20")).not.toBeVisible();
    await waitFor(() => expect(counted.calls.some((c) => c.kind === "home")).toBe(true));
    await userEvent.click(inTheaters());

    expect(screen.getByText("Mine Film 20")).toBeVisible();
    // The theatrical pages were fetched once each; the round trip refetched neither.
    const offsets = (kind: string) =>
      counted.calls.filter((c) => c.kind === kind).map((c) => c.offset);
    expect(offsets("theatrical")).toEqual(["0", "20"]);
    expect(offsets("home")).toEqual(["0"]);
  });

  it("shows an inline retry when At home fails to load, leaving the theatrical page alone", async () => {
    let fail = true;
    const paged = publicCalendarHandler(publicHomeItems);
    server.use(
      unauthMeHandler(),
      http.get(`${base}/calendar`, (info) =>
        fail
          ? HttpResponse.json({ detail: "server_error" }, { status: 500 })
          : (paged as unknown as { resolver: (i: typeof info) => Response }).resolver(info),
      ),
    );
    renderCalendar();
    await accountResolvedAs("anonymous");

    await userEvent.click(atHome());
    expect(await screen.findByText(/couldn't load home releases just now/i)).toBeVisible();

    await userEvent.click(inTheaters());
    expect(screen.getByText("Public Odyssey")).toBeVisible();

    await userEvent.click(atHome());
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Home Heat")).toBeVisible();
  });

  it("keeps a loaded At home page when a later refetch of it fails", async () => {
    let fail = false;
    const paged = publicCalendarHandler(publicHomeItems);
    server.use(
      unauthMeHandler(),
      http.get(`${base}/calendar`, (info) =>
        fail
          ? HttpResponse.json({ detail: "server_error" }, { status: 500 })
          : (paged as unknown as { resolver: (i: typeof info) => Response }).resolver(info),
      ),
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      {
        path: "/calendar/*",
        Component: () => <CalendarAt calendar={publicCalendar} seededKind="theatrical" />,
      },
      { path: "/film/:slug", Component: () => null },
    ]);
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/calendar"]} />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await userEvent.click(await screen.findByRole("radio", { name: "At home" }));
    expect(await screen.findByText("Home Heat")).toBeVisible();

    fail = true;
    // React Query notifies its observers on a timer, so let that tick land inside `act` too.
    await act(async () => {
      await qc.refetchQueries({ queryKey: ["calendar", "home"] });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(qc.getQueryState(["calendar", "home", 20])?.status).toBe("error");

    expect(screen.getByText("Home Heat")).toBeVisible();
    expect(screen.queryByText(/couldn't load home releases/i)).toBeNull();
  });
});

/** The At home rows the loader server-renders for an At home address. */
const publicHomeCalendar: CalendarResponse = {
  items: publicHomeItems,
  total: 1,
  limit: 20,
  offset: 0,
};

describe("calendar view — every view is an address (NEU-1544)", () => {
  it("reads the tab and the kind from the address", async () => {
    server.use(
      meHandler({ entitled: true }),
      myFilmsCalendarHandler([
        ...myFilmsItems,
        item({
          film_ref: "mine-home",
          film_title: "Mine At Home",
          release_date: "2026-10-01",
          release_type: "digital",
        }),
      ]),
    );
    renderCalendar(publicHomeCalendar, "/calendar/my-films/at-home");

    expect(await screen.findByText("Mine At Home")).toBeVisible();
    expect(myFilmsTab()).toHaveAttribute("aria-selected", "true");
    expect(atHome()).toHaveAttribute("aria-checked", "true");
    expect(inTheaters()).toHaveAttribute("aria-checked", "false");
  });

  it("server-renders the At home address from the loader's rows, with no browser fetch", async () => {
    const counted = countingPublicCalendar(publicHomeItems);
    server.use(unauthMeHandler(), counted.handler);
    renderCalendar(publicHomeCalendar, "/calendar/at-home");

    await accountResolvedAs("anonymous");
    expect(tabStrip()).toBeNull();
    expect(atHome()).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("Home Heat")).toBeVisible();
    // The seeded panel is the loader's kind, not hardcoded In theaters.
    expect(counted.calls).toEqual([]);
  });

  it("fetches In theaters from the browser when the page was entered At home", async () => {
    const counted = countingPublicCalendar(publicCalendar.items);
    server.use(unauthMeHandler(), counted.handler);
    renderCalendar(publicHomeCalendar, "/calendar/at-home");
    await accountResolvedAs("anonymous");

    await userEvent.click(inTheaters());

    expect(currentPath()).toBe("/calendar");
    expect(await screen.findByText("Public Odyssey")).toBeVisible();
    expect(screen.getByText("Home Heat")).not.toBeVisible();
    expect(counted.calls).toEqual([{ kind: "theatrical", offset: "0" }]);
  });

  it("makes every tab and kind a link that keeps the other axis", async () => {
    server.use(meHandler({ entitled: true }), myFilmsCalendarHandler(myFilmsItems));
    renderCalendar(publicHomeCalendar, "/calendar/my-films/at-home");
    await screen.findByRole("tablist", { name: "Calendar view" });

    for (const control of [myFilmsTab(), allReleasesTab(), inTheaters(), atHome()]) {
      expect(control.tagName).toBe("A");
    }
    expect(myFilmsTab()).toHaveAttribute("href", "/calendar/my-films/at-home");
    expect(allReleasesTab()).toHaveAttribute("href", "/calendar/at-home");
    expect(inTheaters()).toHaveAttribute("href", "/calendar/my-films");
    expect(atHome()).toHaveAttribute("href", "/calendar/my-films/at-home");

    await userEvent.click(allReleasesTab());
    expect(currentPath()).toBe("/calendar/at-home");
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "true");
    expect(atHome()).toHaveAttribute("aria-checked", "true");
  });

  it("pushes each switch, so Back retraces them", async () => {
    server.use(
      meHandler({ entitled: true }),
      myFilmsCalendarHandler(myFilmsItems),
      publicCalendarHandler(publicHomeItems),
    );
    renderCalendar();
    await screen.findByRole("tablist", { name: "Calendar view" });
    // `/calendar` is All releases for everyone, an entitled reader included (D-1544.1).
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "true");

    await userEvent.click(atHome());
    expect(currentPath()).toBe("/calendar/at-home");
    await userEvent.click(myFilmsTab());
    expect(currentPath()).toBe("/calendar/my-films/at-home");

    await goBack();
    expect(currentPath()).toBe("/calendar/at-home");
    expect(allReleasesTab()).toHaveAttribute("aria-selected", "true");
    await goBack();
    expect(currentPath()).toBe("/calendar");
    expect(inTheaters()).toHaveAttribute("aria-checked", "true");
    await goBack();
    expect(screen.getByRole("heading", { name: "Elsewhere" })).toBeInTheDocument();
  });

  it("sends Browse all releases to the same kind under All releases", async () => {
    server.use(
      meHandler({ entitled: true }),
      emptyMyFilmsCalendarHandler(),
      publicCalendarHandler(publicHomeItems),
    );
    renderCalendar(publicHomeCalendar, "/calendar/my-films/at-home");

    await screen.findByText(/none of the films you follow has a home release date yet/i);
    const browse = screen.getByRole("link", { name: /browse all releases/i });
    expect(browse).toHaveAttribute("href", "/calendar/at-home");
    await userEvent.click(browse);
    expect(currentPath()).toBe("/calendar/at-home");
    expect(screen.getByText("Home Heat")).toBeVisible();
  });
});

describe("calendar view — a My films address without a grant (D-1544.2)", () => {
  it.each([
    ["an anonymous visitor", () => unauthMeHandler(), "anonymous"],
    ["a reader without a grant", () => meHandler({ entitled: false }), "locked"],
  ] as const)("replaces %s onto the public twin", async (_, me, state) => {
    server.use(me(), publicCalendarHandler(publicHomeItems));
    renderCalendar(publicHomeCalendar, "/calendar/my-films/at-home");

    await accountResolvedAs(state);
    await waitFor(() => expect(currentPath()).toBe("/calendar/at-home"));
    expect(tabStrip()).toBeNull();
    expect(screen.getByText("Home Heat")).toBeVisible();

    // Replaced, not pushed: Back leaves the calendar instead of bouncing off the redirect.
    await goBack();
    expect(screen.getByRole("heading", { name: "Elsewhere" })).toBeInTheDocument();
  });

  it("waits for a slow /me rather than reading its first render as anonymous", async () => {
    server.use(
      http.get(`${base}/me`, async () => {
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
      myFilmsCalendarHandler(myFilmsItems),
    );
    renderCalendar(publicHomeCalendar, "/calendar/my-films/at-home");

    expect(await screen.findByRole("tablist", { name: "Calendar view" })).toBeInTheDocument();
    expect(currentPath()).toBe("/calendar/my-films/at-home");
    expect(myFilmsTab()).toHaveAttribute("aria-selected", "true");
  });

  it("does not redirect a hinted reader while /me is in flight", async () => {
    writeTimelineHint({ entitled: true } as AuthedUser);
    let answered = false;
    server.use(
      http.get(`${base}/me`, async () => {
        await delay(50);
        answered = true;
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
    renderCalendar(publicHomeCalendar, "/calendar/my-films/at-home");

    expect(currentPath()).toBe("/calendar/my-films/at-home");
    await waitFor(() => expect(answered).toBe(true));
    // Once it settles as anonymous, the hint was wrong and the page moves.
    await waitFor(() => expect(currentPath()).toBe("/calendar/at-home"));
  });
});
