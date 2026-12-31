import { createRoutesStub, RouterContextProvider } from "react-router";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";
import { env } from "@/env";
import { cloudflareContext, type AppEnv } from "@/lib/load-context";
import { AuthProviders } from "@/test/auth-providers";
import { makeSubscription, meHandler, unauthMeHandler } from "@/test/msw/me";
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

const page = (now: string) => (
  <SubscribePage {...({ loaderData: { now } } as unknown as Parameters<typeof SubscribePage>[0])} />
);

function stub(now = NOW) {
  return createRoutesStub([
    { path: "/subscribe", Component: () => <AuthProviders>{page(now)}</AuthProviders> },
    { path: "/me/settings", Component: () => <p>settings page</p> },
  ]);
}

function renderPage() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(NOW);
  const Stub = stub();
  return render(<Stub initialEntries={["/subscribe"]} />);
}

/** The plan's button once it can be pressed, which is once the account has been asked for. */
async function planButton(name: RegExp) {
  const button = await screen.findByRole("button", { name });
  await waitFor(() => expect(button).toBeEnabled());
  return button;
}

/** `POST /billing/checkout`, recording the plans it was asked for. */
function checkoutHandler(answer: () => Response = () => HttpResponse.json({ url: CHECKOUT_URL })) {
  const bodies: unknown[] = [];
  const handler = http.post(`${env.apiBaseUrl}/billing/checkout`, async ({ request }) => {
    bodies.push(await request.json());
    return answer();
  });
  return { handler, bodies };
}

describe("subscribe route loader", () => {
  it("answers while the subscription is on sale", async () => {
    server.use(signupPolicyHandler({ billing_enabled: true }));
    const { now } = await callLoader();
    expect(Number.isNaN(Date.parse(now))).toBe(false);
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
    await waitFor(() => expect(container).not.toHaveTextContent(/don't need an account/i));
    await planButton(/monthly/i);
    expect(container).not.toHaveTextContent(/subscribed before/i);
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

  it.each([
    [/monthly/i, "monthly"],
    [/annual/i, "annual"],
  ])("posts the plan of the button pressed (%s) and goes to Checkout", async (name, plan) => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const checkout = checkoutHandler();
    server.use(checkout.handler);
    renderPage();
    await userEvent.click(await planButton(name));
    await waitFor(() => expect(assign).toHaveBeenCalledWith(CHECKOUT_URL));
    expect(checkout.bodies).toEqual([{ plan }]);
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
    expect(await planButton(/monthly/i)).toBeInTheDocument();
  });

  it("promises no second trial to an account whose subscription ended", async () => {
    server.use(meHandler({ subscription: makeSubscription({ status: "canceled" }) }));
    const { container } = renderPage();
    await planButton(/monthly/i);
    expect(container).toHaveTextContent("$4 a month, charged today");
    expect(container).not.toHaveTextContent(/free until|14-day/i);
    expect(container).toHaveTextContent("US only");
  });

  it("offers nothing to press until the account is known", async () => {
    let answer = () => {};
    const asked = new Promise<void>((resolve) => (answer = resolve));
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await asked;
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
    renderPage();
    expect(await screen.findByRole("button", { name: /monthly/i })).toBeDisabled();
    answer();
    await planButton(/monthly/i);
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
  });

  it("shows the same as a subscriber sees when Checkout answers already_subscribed", async () => {
    server.use(
      meHandler(),
      checkoutHandler(() => HttpResponse.json({ detail: "already_subscribed" }, { status: 409 }))
        .handler,
    );
    renderPage();
    await userEvent.click(await planButton(/monthly/i));
    expect(await screen.findByRole("heading", { name: /you're subscribed/i })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it.each([
    [503, { detail: "stripe_unavailable" }, /couldn't open checkout/i],
    [429, { detail: "rate_limited", retry_after: 120 }, /try again in 2 minutes/i],
  ])("says so when Checkout answers %i, and leaves the plans", async (status, body, message) => {
    server.use(
      unauthMeHandler(),
      checkoutHandler(() => HttpResponse.json(body, { status })).handler,
    );
    renderPage();
    await userEvent.click(await planButton(/annual/i));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(await planButton(/annual/i)).toBeInTheDocument();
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
