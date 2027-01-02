import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Link, Outlet, createRoutesStub } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { billingOnPolicy } from "@/test/msw/signup-policy";
import { myWaitlistHandlers } from "@/test/msw/waitlist";
import { LockedDeliverySection } from "@/components/settings/LockedDeliverySection";
import { RequireEntitled } from "./RequireEntitled";

function renderGate() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    {
      path: "/me",
      Component: RequireEntitled,
      children: [{ path: "import", Component: () => <p>Import page</p> }],
    },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/me/import"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const LOCKED_IMPORTS = { level: 1, name: "Imports are part of the subscription" } as const;

describe("RequireEntitled", () => {
  it("lets an entitled account through to the page", async () => {
    server.use(meHandler({ entitled: true }));
    renderGate();
    expect(await screen.findByText("Import page")).toBeInTheDocument();
  });

  it("shows a free account imports as a locked feature, with the waitlist while billing is off", async () => {
    server.use(meHandler({ entitled: false }));
    renderGate();

    expect(await screen.findByRole("heading", LOCKED_IMPORTS)).toBeInTheDocument();
    expect(
      screen.getByText(
        "Bring your Letterboxd or TMDB watchlist in and follow every film on it at once.",
      ),
    ).toBeInTheDocument();
    expect(
      await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
    expect(screen.queryByText("Import page")).not.toBeInTheDocument();
  });

  it("offers Subscribe in place of the waitlist when billing is on (FT-26)", async () => {
    server.use(meHandler({ entitled: false }), billingOnPolicy());
    renderGate();

    expect(await screen.findByRole("link", { name: "Subscribe" })).toHaveAttribute(
      "href",
      "/subscribe",
    );
    expect(screen.getByRole("heading", LOCKED_IMPORTS)).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Tell me when subscriptions open" }),
    ).not.toBeInTheDocument();
  });

  it("asks an entitled account with an unverified address to confirm it, and sells it nothing", async () => {
    // The import routes refuse it too (FT-4), and it already has what the offer sells.
    server.use(meHandler({ entitled: true, email_verified: false }), billingOnPolicy());
    renderGate();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Confirm your email to follow" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send the link again" })).toBeInTheDocument();
    expect(screen.queryByText("Import page")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
  });

  it("shows a join made on one locked page on the next, from the cache, with no flash (WL-19)", async () => {
    const waitlist = myWaitlistHandlers();
    server.use(meHandler({ entitled: false, email: "locked@example.com" }), ...waitlist.handlers);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      {
        path: "/me",
        Component: () => (
          <>
            <nav>
              <Link to="/me/settings">Settings</Link>
            </nav>
            <Outlet />
          </>
        ),
        children: [
          {
            Component: RequireEntitled,
            children: [{ path: "import", Component: () => <p>Import page</p> }],
          },
          { path: "settings", Component: LockedDeliverySection },
        ],
      },
    ]);
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/me/import"]} />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
    );
    await screen.findByText(/You're on the list/);
    // The join wrote its answer into the cache: the membership was read once, before it.
    expect(waitlist.calls.get).toBe(1);
    await userEvent.click(screen.getByRole("link", { name: "Settings" }));

    // `getBy`, not `findBy`: the joined state is there in the same render as the section,
    // read from the cache the join wrote, never an empty control waiting on a refetch.
    await screen.findByRole("heading", { name: /delivery is not open yet/i });
    expect(
      screen.getByText(
        "You're on the list. We'll email locked@example.com once, when subscriptions open.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Tell me when subscriptions open" }),
    ).not.toBeInTheDocument();
  });
});
