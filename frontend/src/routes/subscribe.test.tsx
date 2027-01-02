import { createRoutesStub, RouterContextProvider } from "react-router";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { env } from "@/env";
import { cloudflareContext, type AppEnv } from "@/lib/load-context";
import { AuthProviders } from "@/test/auth-providers";
import { makeAuthedUser, makeSubscription, meHandler } from "@/test/msw/me";
import { server } from "@/test/msw/server";
import { signupPolicyFails, signupPolicyHandler } from "@/test/msw/signup-policy";
import SubscribePage, { ErrorBoundary, loader, meta } from "@/routes/subscribe";

/** Noon on December 28 in New York, so 14 days on is January 11 in every US time zone. */
const NOW = "2026-12-28T17:00:00Z";
const CHECKOUT_URL = "https://checkout.stripe.com/c/pay/cs_test_1";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function callLoader(opts: { env?: Partial<AppEnv>; headers?: Record<string, string> } = {}) {
  const context = new RouterContextProvider();
  context.set(cloudflareContext, { env: { API_BASE_URL: env.apiBaseUrl, ...opts.env } });
  return loader({
    request: new Request("https://upmovies.example/subscribe", { headers: opts.headers }),
    context,
    params: {},
  } as unknown as Parameters<typeof loader>[0]);
}

const page = (now: string, freeFollowLimit = 5) => (
  <SubscribePage
    {...({ loaderData: { now, freeFollowLimit } } as unknown as Parameters<
      typeof SubscribePage
    >[0])}
  />
);

function stub(now = NOW) {
  return createRoutesStub([
    { path: "/subscribe", Component: () => <AuthProviders>{page(now)}</AuthProviders> },
    { path: "/me/settings", Component: () => <p>settings page</p> },
    { path: "/signup", Component: () => <p>signup page</p> },
  ]);
}

function renderPage() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(NOW);
  const Stub = stub();
  return render(<Stub initialEntries={["/subscribe"]} />);
}

/** A visitor's way to a plan: a link to make the account it is bought with. */
const planButton = (name: RegExp) => screen.findByRole("link", { name });

/** A signed-in account's plan button once it can be pressed, which opens Checkout. */
async function checkoutButton(name: RegExp) {
  const button = await screen.findByRole("button", { name });
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

/** One column of the comparison, by its heading. */
const column = (name: string) => within(screen.getByRole("region", { name }));

/** `POST /billing/checkout`, recording the plans it was asked for and the CSRF header of each. */
function checkoutHandler(answer: () => Response = () => HttpResponse.json({ url: CHECKOUT_URL })) {
  const bodies: unknown[] = [];
  const csrf: (string | null)[] = [];
  const handler = http.post(`${env.apiBaseUrl}/billing/checkout`, async ({ request }) => {
    bodies.push(await request.json());
    csrf.push(request.headers.get("X-CSRF-Token"));
    return answer();
  });
  return { handler, bodies, csrf };
}

describe("subscribe route loader", () => {
  it("answers while the subscription is on sale", async () => {
    server.use(signupPolicyHandler({ billing_enabled: true }));
    const { now } = await callLoader();
    expect(Number.isNaN(Date.parse(now))).toBe(false);
  });

  it("gives the server render both columns and the policy's follow limit (FT-27)", async () => {
    server.use(signupPolicyHandler({ billing_enabled: true, free_follow_limit: 7 }));
    const { now, freeFollowLimit } = await callLoader();
    const Stub = createRoutesStub([
      {
        path: "/subscribe",
        Component: () => <AuthProviders>{page(now, freeFollowLimit)}</AuthProviders>,
      },
    ]);
    const container = document.createElement("div");
    container.innerHTML = renderToString(<Stub initialEntries={["/subscribe"]} />);
    document.body.append(container);
    onTestFinished(() => container.remove());
    const columns = within(container);
    const free = columns.getByRole("region", { name: "Free" });
    expect(free).toHaveTextContent("7 follows");
    expect(free).toHaveTextContent("Your own feed and calendar");
    expect(free).toHaveTextContent("A weekly digest");
    const subscription = columns.getByRole("region", { name: "Subscription" });
    expect(subscription).toHaveTextContent("Unlimited follows");
    expect(subscription).toHaveTextContent("A daily or weekly digest");
    expect(subscription).toHaveTextContent("Import your Letterboxd or TMDB watchlist");
    expect(subscription).toHaveTextContent("A calendar feed for your calendar app");
    expect(subscription).toHaveTextContent("$4 a month");
    expect(subscription).toHaveTextContent("$40 a year");
    // The server's page is the visitor's: links that work before hydration, and no alert.
    expect(columns.getByRole("link", { name: "Start free" })).toHaveAttribute("href", "/signup");
    expect(columns.getByRole("link", { name: /monthly/i })).toHaveAttribute(
      "href",
      "/signup?next=%2Fsubscribe",
    );
    expect(columns.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("throws a 404 while it is not", async () => {
    server.use(signupPolicyHandler({ billing_enabled: false }));
    await expect(callLoader()).rejects.toMatchObject({ status: 404 });
  });

  it("signs the policy read with the visitor's IP", async () => {
    let captured: Headers | undefined;
    server.use(
      http.get(`${env.apiBaseUrl}/auth/signup-policy`, ({ request }) => {
        captured = request.headers;
        return HttpResponse.json({ billing_enabled: true });
      }),
    );
    await callLoader({
      env: { SSR_ORIGIN_SECRET: "s3cret" },
      headers: { "CF-Connecting-IP": "203.0.113.7" },
    });
    expect(captured?.get("X-Backlotter-Origin")).toBe("s3cret");
    expect(captured?.get("X-Backlotter-Client-IP")).toBe("203.0.113.7");
  });

  it("does not turn a failed policy read into a 404", async () => {
    server.use(signupPolicyFails());
    await expect(callLoader()).rejects.toThrow(/signup-policy failed: 500/);
  });

  it("answers the busy 503 when the API sheds the read", async () => {
    server.use(
      http.get(`${env.apiBaseUrl}/auth/signup-policy`, () =>
        HttpResponse.json({ detail: "overloaded", retry_after: 5 }, { status: 503 }),
      ),
    );
    await expect(callLoader()).rejects.toMatchObject({ init: { status: 503 } });
  });
});

describe("subscribe route meta", () => {
  const metaFor = (loaderData: unknown) =>
    meta({ loaderData, location: { pathname: "/subscribe" } } as unknown as Parameters<
      typeof meta
    >[0]);

  it("is indexable while on sale and not while it is a 404", () => {
    const noindex = { name: "robots", content: "noindex" };
    expect(metaFor({ now: NOW })).not.toContainEqual(noindex);
    expect(metaFor(undefined)).toContainEqual(noindex);
  });
});

describe("subscribe page", () => {
  it("states both prices, the trial, US only, and the date of the first charge", async () => {
    const { container } = renderPage();
    await planButton(/monthly/i);
    expect(container).toHaveTextContent("$4 a month");
    expect(container).toHaveTextContent("$40 a year");
    expect(container).toHaveTextContent("14-day");
    expect(container).toHaveTextContent("US only");
    expect(container).toHaveTextContent("Free until January 11, then $4 a month");
    expect(container).toHaveTextContent("Free until January 11, then $40 a year");
  });

  it("says what subscribing agrees to, under the plans, with both links (NEU-3440)", async () => {
    const { container } = renderPage();
    const annual = await planButton(/annual/i);
    expect(container).toHaveTextContent(
      "By subscribing you agree to our Terms of Service and Privacy Policy.",
    );
    const terms = screen.getByRole("link", { name: "Terms of Service" });
    expect(terms).toHaveAttribute("href", "/terms");
    expect(screen.getByRole("link", { name: "Privacy Policy" })).toHaveAttribute(
      "href",
      "/privacy",
    );
    const after = (a: Node, b: Node) =>
      Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(after(annual, terms)).toBe(true);
    expect(after(terms, screen.getByText(/starts with a 14-day free trial/i))).toBe(true);
  });

  it("links to support for a question before buying (NEU-3406)", async () => {
    const { container } = renderPage();
    await planButton(/monthly/i);
    expect(container).toHaveTextContent("Questions before you buy? See Support.");
    expect(screen.getByRole("link", { name: "Support" })).toHaveAttribute("href", "/support");
  });

  it("tells a signed-out visitor who has subscribed before to sign in first (NEU-3442)", async () => {
    const { container } = renderPage();
    await planButton(/monthly/i);
    expect(container).toHaveTextContent(
      "Subscribed before? Sign in first. Each account gets one free trial.",
    );
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute(
      "href",
      "/login?next=%2Fsubscribe",
    );
  });

  it("does not tell a signed-in buyer to sign in (NEU-3442)", async () => {
    server.use(meHandler());
    const { container } = renderPage();
    await checkoutButton(/monthly/i);
    expect(container).not.toHaveTextContent(/subscribed before|free account first/i);
    expect(screen.queryByRole("link", { name: "Sign in" })).not.toBeInTheDocument();
  });

  it("server-renders a date no later than the buyer's, and corrects it without a mismatch", async () => {
    // Already December 28 for the buyer (UTC here), still the 27th in Honolulu.
    const now = "2026-12-28T05:00:00Z";
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(now);
    const Stub = stub(now);
    const app = <Stub initialEntries={["/subscribe"]} />;
    const container = document.createElement("div");
    container.innerHTML = renderToString(app);
    document.body.append(container);
    expect(container).toHaveTextContent("Free until January 10, then $4 a month");

    const onRecoverableError = vi.fn();
    const root = await act(async () => hydrateRoot(container, app, { onRecoverableError }));
    expect(container).toHaveTextContent("Free until January 11, then $4 a month");
    expect(onRecoverableError).not.toHaveBeenCalled();
    act(() => root.unmount());
    container.remove();
  });

  it("sends a visitor to make an account, from either column, and opens no Checkout", async () => {
    const checkout = checkoutHandler();
    server.use(checkout.handler);
    const { container } = renderPage();
    await waitFor(() => expect(container).toHaveTextContent(/free account first/i));
    expect(column("Free").getByRole("link", { name: "Start free" })).toHaveAttribute(
      "href",
      "/signup",
    );
    for (const name of [/monthly/i, /annual/i]) {
      expect(column("Subscription").getByRole("link", { name })).toHaveAttribute(
        "href",
        "/signup?next=%2Fsubscribe",
      );
    }
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    await userEvent.click(await planButton(/monthly/i));
    expect(await screen.findByText("signup page")).toBeInTheDocument();
    expect(checkout.bodies).toEqual([]);
  });

  it("asks an unverified account to confirm its email, and offers no plan button", async () => {
    const resends: unknown[] = [];
    server.use(
      meHandler({ email: "new@example.com", email_verified: false }),
      http.post(`${env.apiBaseUrl}/auth/verify/request`, async ({ request }) => {
        resends.push(await request.json());
        return new HttpResponse(null, { status: 202 });
      }),
    );
    const { container } = renderPage();
    const panel = await screen.findByRole("region", { name: "Confirm your email to subscribe" });
    expect(panel).toHaveTextContent(
      "We sent a link to new@example.com. Open it and you can subscribe.",
    );
    expect(container).toHaveTextContent("$4 a month");
    for (const role of ["link", "button"]) {
      expect(screen.queryByRole(role, { name: /choose|start free/i })).not.toBeInTheDocument();
    }
    await userEvent.click(screen.getByRole("button", { name: "Send the link again" }));
    expect(await screen.findByText(/^Sent\. Check new@example\.com/)).toBeInTheDocument();
    expect(resends).toEqual([{ email: "new@example.com", next: "/subscribe" }]);
  });

  it("marks a free account's own column, with nothing to press in it", async () => {
    server.use(meHandler());
    renderPage();
    expect(await screen.findByText("Your current account")).toBeInTheDocument();
    expect(column("Free").getByText("Your current account")).toBeInTheDocument();
    expect(column("Free").queryByRole("link")).not.toBeInTheDocument();
    expect(column("Free").queryByRole("button")).not.toBeInTheDocument();
  });

  it.each([
    [/monthly/i, "monthly"],
    [/annual/i, "annual"],
  ])("posts the plan of the button pressed (%s) and goes to Checkout", async (name, plan) => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const checkout = checkoutHandler();
    server.use(meHandler(), checkout.handler);
    renderPage();
    await userEvent.click(await checkoutButton(name));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(CHECKOUT_URL));
    expect(checkout.bodies).toEqual([{ plan }]);
    expect(checkout.csrf).toEqual(["test-csrf"]);
  });

  it("shows a subscriber that they are subscribed, and no plan button", async () => {
    server.use(meHandler({ entitled: true, subscription: makeSubscription() }));
    renderPage();
    expect(await screen.findByRole("heading", { name: /you're subscribed/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /settings/i })).toHaveAttribute("href", "/me/settings");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByText(/by subscribing you agree/i)).not.toBeInTheDocument();
  });

  it("offers the plans to an account whose access is a comp", async () => {
    server.use(meHandler({ entitled: true }));
    renderPage();
    expect(await checkoutButton(/monthly/i)).toBeInTheDocument();
    expect(screen.queryByText("Your current account")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Start free" })).not.toBeInTheDocument();
  });

  it("promises no second trial to an account whose subscription ended", async () => {
    server.use(meHandler({ subscription: makeSubscription({ status: "canceled" }) }));
    const { container } = renderPage();
    await checkoutButton(/monthly/i);
    expect(container).toHaveTextContent("$4 a month, charged today");
    expect(container).not.toHaveTextContent(/free until|14-day/i);
    expect(container).toHaveTextContent("US only");
  });

  it("shows a visitor's page until the account is known, then its own", async () => {
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await asked;
        return HttpResponse.json(makeAuthedUser());
      }),
    );
    renderPage();
    expect(await planButton(/monthly/i)).toHaveAttribute("href", "/signup?next=%2Fsubscribe");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    answer();
    await checkoutButton(/monthly/i);
    expect(screen.queryByRole("link", { name: /monthly/i })).not.toBeInTheDocument();
  });

  it("offers nothing to press when the account could not be read, and says so", async () => {
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () =>
        HttpResponse.json({ detail: "overloaded" }, { status: 503 }),
      ),
    );
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't check your account/i);
    expect(screen.getByRole("button", { name: /monthly/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /annual/i })).toBeDisabled();
    expect(
      screen.queryByRole("link", { name: /monthly|annual|start free/i }),
    ).not.toBeInTheDocument();
  });

  it("shows the same as a subscriber sees when Checkout answers already_subscribed", async () => {
    server.use(
      meHandler(),
      checkoutHandler(() => HttpResponse.json({ detail: "already_subscribed" }, { status: 409 }))
        .handler,
    );
    renderPage();
    await userEvent.click(await checkoutButton(/monthly/i));
    expect(await screen.findByRole("heading", { name: /you're subscribed/i })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it.each([
    [503, { detail: "stripe_unavailable" }, /couldn't open checkout/i],
    [429, { detail: "rate_limited", retry_after: 120 }, /try again in 2 minutes/i],
  ])("says so when Checkout answers %i, and leaves the plans", async (status, body, message) => {
    server.use(meHandler(), checkoutHandler(() => HttpResponse.json(body, { status })).handler);
    renderPage();
    await userEvent.click(await checkoutButton(/annual/i));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(await checkoutButton(/annual/i)).toBeInTheDocument();
  });
});

describe("subscribe route ErrorBoundary", () => {
  const boundary = (status: number) => {
    const Stub = createRoutesStub([
      {
        path: "/subscribe",
        Component: () => (
          <ErrorBoundary error={{ status, statusText: "", internal: false, data: null }} />
        ),
      },
    ]);
    render(<Stub initialEntries={["/subscribe"]} />);
  };

  it("says the page is not there on a 404", async () => {
    boundary(404);
    expect(await screen.findByRole("heading", { name: /page not found/i })).toBeInTheDocument();
  });

  it("renders the busy page on a 503", async () => {
    boundary(503);
    expect(await screen.findByRole("heading", { name: /busy right now/i })).toBeInTheDocument();
  });
});
