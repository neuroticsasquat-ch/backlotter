import { createRoutesStub, RouterContextProvider } from "react-router";
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { env } from "@/env";
import { cloudflareContext } from "@/lib/load-context";
import { AuthProviders } from "@/test/auth-providers";
import { makeAuthedUser, meHandler, unauthMeHandler } from "@/test/msw/me";
import { server } from "@/test/msw/server";
import { signupPolicyHandler } from "@/test/msw/signup-policy";
import SubscribeDonePage, { loader, meta } from "@/routes/subscribe-done";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
});

function callLoader() {
  const context = new RouterContextProvider();
  context.set(cloudflareContext, { env: { API_BASE_URL: env.apiBaseUrl } });
  return loader({
    request: new Request("https://upmovies.example/subscribe/done"),
    context,
    params: {},
  } as unknown as Parameters<typeof loader>[0]);
}

function renderPage() {
  const Stub = createRoutesStub([
    {
      path: "/subscribe/done",
      Component: () => (
        <AuthProviders>
          <SubscribeDonePage />
        </AuthProviders>
      ),
    },
  ]);
  return render(<Stub initialEntries={["/subscribe/done"]} />);
}

/** `/me` for a signed-in account, entitled from the `entitledFrom`th read on. */
function meEntitledFrom(entitledFrom: number) {
  const reads = { count: 0 };
  const handler = http.get(`${env.apiBaseUrl}/me`, () => {
    reads.count += 1;
    return HttpResponse.json(makeAuthedUser({ entitled: reads.count >= entitledFrom }));
  });
  return { handler, reads };
}

const helpLink = () => screen.queryByRole("link", { name: "Get help" });
const timelineLink = () => screen.queryByRole("link", { name: /my feed/i });
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("subscribe/done route loader", () => {
  it("answers while the subscription is on sale, and throws a 404 while it is not", async () => {
    server.use(signupPolicyHandler({ billing_enabled: true }));
    await expect(callLoader()).resolves.toBeNull();
    server.use(signupPolicyHandler({ billing_enabled: false }));
    await expect(callLoader()).rejects.toMatchObject({ status: 404 });
  });

  it("is never indexed", () => {
    const tags = meta({
      location: { pathname: "/subscribe/done" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ name: "robots", content: "noindex" });
  });
});

describe("subscribe/done page", () => {
  it("tells a signed-out buyer to check their mail for the link to set a password", async () => {
    server.use(unauthMeHandler());
    const { container } = renderPage();
    expect(await screen.findByRole("heading", { name: /check your email/i })).toBeInTheDocument();
    expect(container).toHaveTextContent(/link to set a password/i);
    expect(container).toHaveTextContent("Nothing arrived, or something looks wrong? Get help.");
    expect(helpLink()).toHaveAttribute("href", "/support");
    expect(timelineLink()).not.toBeInTheDocument();
  });

  it("links to the timeline at once for an account that already has access", async () => {
    server.use(meHandler({ entitled: true }));
    renderPage();
    expect(await screen.findByRole("link", { name: /my feed/i })).toHaveAttribute("href", "/");
  });

  it("waits for `/me` to report access, then links to the timeline and stops asking", async () => {
    const me = meEntitledFrom(3);
    server.use(me.handler);
    renderPage();
    expect(await screen.findByText(/confirming your payment/i)).toBeInTheDocument();
    expect(timelineLink()).not.toBeInTheDocument();

    await advance(6_000);
    await waitFor(() => expect(timelineLink()).toBeInTheDocument());
    expect(me.reads.count).toBe(3);
    await advance(10_000);
    expect(me.reads.count).toBe(3);
  });

  it("keeps asking after a read that failed, and does not take it for signed out", async () => {
    let reads = 0;
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () => {
        reads += 1;
        return reads === 1
          ? HttpResponse.json({ detail: "overloaded" }, { status: 503 })
          : HttpResponse.json(makeAuthedUser({ entitled: true }));
      }),
    );
    renderPage();
    await waitFor(() => expect(reads).toBe(1));
    await advance(500);
    expect(screen.queryByText(/check your email/i)).not.toBeInTheDocument();
    await advance(3_000);
    await waitFor(() => expect(timelineLink()).toBeInTheDocument());
  });

  it("says to check back after 30 seconds without access, and stops asking", async () => {
    const me = meEntitledFrom(Infinity);
    server.use(me.handler);
    renderPage();
    await screen.findByText(/confirming your payment/i);
    await advance(25_000);
    expect(screen.queryByText(/check back/i)).not.toBeInTheDocument();
    expect(helpLink()).not.toBeInTheDocument();

    await advance(6_000);
    expect(await screen.findByText(/check back/i)).toBeInTheDocument();
    expect(helpLink()).toHaveAttribute("href", "/support");
    expect(timelineLink()).not.toBeInTheDocument();
    const { count } = me.reads;
    await advance(10_000);
    expect(me.reads.count).toBe(count);
  });
});
