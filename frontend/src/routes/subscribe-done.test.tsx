import type { ReactNode } from "react";
import { createRoutesStub, RouterContextProvider, useLocation } from "react-router";
import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { env } from "@/env";
import { cloudflareContext } from "@/lib/load-context";
import { AuthProvider } from "@/components/AuthContext";
import { AuthProviders } from "@/test/auth-providers";
import { makeAuthedUser, meHandler, unauthMeHandler } from "@/test/msw/me";
import { server } from "@/test/msw/server";
import { signupPolicyHandler } from "@/test/msw/signup-policy";
import { publicQueryClient } from "@/routes/public-layout";
import SubscribeDonePage, { loader, meta } from "@/routes/subscribe-done";

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
  publicQueryClient.clear();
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

/** The address the sign-in page was opened at. */
function LoginStub() {
  const { pathname, search } = useLocation();
  return <div data-testid="login">{pathname + search}</div>;
}

/** The public layout's own query client, whose cache outlives a visit to the sign-in page. */
function PublicProviders({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={publicQueryClient}>
      <AuthProvider>{children}</AuthProvider>
    </QueryClientProvider>
  );
}

function renderPage(Providers = AuthProviders) {
  const Stub = createRoutesStub([
    {
      path: "/subscribe/done",
      Component: () => (
        <Providers>
          <SubscribeDonePage />
        </Providers>
      ),
    },
    { path: "/login", Component: LoginStub },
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
  it("sends a signed-out reader to sign in and come back", async () => {
    server.use(unauthMeHandler());
    renderPage();
    expect(await screen.findByTestId("login")).toHaveTextContent("/login?next=%2Fsubscribe%2Fdone");
  });

  it("does not send a reader back to sign in on the answer cached before they did", async () => {
    publicQueryClient.setQueryData(["me"], null);
    server.use(meHandler({ entitled: true }));
    renderPage(PublicProviders);
    expect(await screen.findByRole("link", { name: /my feed/i })).toBeInTheDocument();
    expect(screen.queryByTestId("login")).not.toBeInTheDocument();
  });

  it("does not take that cached answer for signed out when the read replacing it fails", async () => {
    publicQueryClient.setQueryData(["me"], null);
    let reads = 0;
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () => {
        reads += 1;
        // The first read and the client's three retries of it.
        return reads <= 4
          ? HttpResponse.json({ detail: "overloaded" }, { status: 503 })
          : HttpResponse.json(makeAuthedUser({ entitled: true }));
      }),
    );
    renderPage(PublicProviders);
    await advance(8_000);
    await waitFor(() => expect(reads).toBeGreaterThanOrEqual(4));
    await advance(4_000);
    expect(screen.queryByTestId("login")).not.toBeInTheDocument();
    await waitFor(() => expect(timelineLink()).toBeInTheDocument());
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
    expect(screen.queryByTestId("login")).not.toBeInTheDocument();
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
