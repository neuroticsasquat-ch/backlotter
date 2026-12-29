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
      children: [{ path: "follows", Component: () => <p>My follows</p> }],
    },
    { path: "/feed", Component: () => <p>Global feed</p> },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/me/follows"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("RequireEntitled", () => {
  it("lets an entitled account through to the page", async () => {
    server.use(meHandler({ entitled: true }));
    renderGate();
    expect(await screen.findByText("My follows")).toBeInTheDocument();
  });

  it("renders the locked panel for a signed-in account without a grant", async () => {
    server.use(meHandler({ entitled: false }));
    renderGate();

    expect(await screen.findByRole("heading", { name: /not open yet/i })).toBeInTheDocument();
    expect(screen.queryByText("My follows")).not.toBeInTheDocument();
  });

  it("tells a locked account their follows are kept, not deleted (D-40)", async () => {
    server.use(meHandler({ entitled: false }));
    renderGate();

    expect(await screen.findByText(/come back exactly as you left them/i)).toBeInTheDocument();
  });

  it("does not sell anything while billing is off (D-41)", async () => {
    server.use(meHandler({ entitled: false }));
    renderGate();

    expect(await screen.findByText(/nothing to buy yet/i)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /upgrade/i })).not.toBeInTheDocument();
  });

  it("offers Subscribe in place of the waitlist and the sentence when billing is on (SB-15)", async () => {
    server.use(meHandler({ entitled: false }), billingOnPolicy());
    renderGate();

    expect(await screen.findByRole("link", { name: "Subscribe" })).toHaveAttribute(
      "href",
      "/subscribe",
    );
    expect(screen.getByRole("heading", { name: "Follows need a subscription" })).toBeVisible();
    expect(screen.queryByText(/nothing to buy|build that tier/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Tell me when subscriptions open" }),
    ).not.toBeInTheDocument();
    // What the panel promises about a lapsed account's follows holds either way (D-40).
    expect(screen.getByText(/come back exactly as you left them/i)).toBeInTheDocument();
  });

  it("offers the public feed as the thing a locked account can still do", async () => {
    server.use(meHandler({ entitled: false }));
    renderGate();

    expect(
      await screen.findByRole("link", { name: /browse everything we track/i }),
    ).toHaveAttribute("href", "/feed");
  });

  it("offers a locked account the waitlist, above the way out to the feed (WL-19)", async () => {
    server.use(meHandler({ entitled: false }));
    renderGate();

    const join = await screen.findByRole("button", { name: "Tell me when subscriptions open" });
    const feed = screen.getByRole("link", { name: /browse everything we track/i });
    expect(join.compareDocumentPosition(feed) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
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
            children: [{ path: "follows", Component: () => <p>My follows</p> }],
          },
          { path: "settings", Component: LockedDeliverySection },
        ],
      },
    ]);
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/me/follows"]} />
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
