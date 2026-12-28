import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoutesStub } from "react-router";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { env } from "@/env";
import type { AdminUser } from "@/api/types";
import { AuthProvider } from "@/components/AuthContext";
import RequireAdmin from "@/components/RequireAdmin";
import { AdminUsers } from "./AdminUsers";

const base = env.apiBaseUrl;

// Frozen so "one year out" and the active/expired split are deterministic rather than
// relative to whenever the suite happens to run.
const NOW = new Date("2026-09-17T12:00:00Z");

function makeUser(overrides: Partial<AdminUser> = {}): AdminUser {
  return {
    id: "u1",
    email: "alice@example.com",
    is_admin: false,
    email_verified_at: "2026-01-02T00:00:00Z",
    entitled_until: null,
    comp_until: null,
    subscription_status: null,
    subscription_plan: null,
    created_at: "2026-01-01T00:00:00Z",
    purge_after: null,
    ...overrides,
  };
}

/** An account whose access is its comp alone, as the backend derives it (SB-10). */
function makeComped(until: string, overrides: Partial<AdminUser> = {}): AdminUser {
  return makeUser({ comp_until: until, entitled_until: until, ...overrides });
}

/** A row's cell by its column heading, so an assertion names which of the dates it reads. */
function cell(email: string, heading: string): HTMLElement {
  const column = screen.getAllByRole("columnheader").findIndex((h) => h.textContent === heading);
  return within(screen.getByText(email).closest("tr")!).getAllByRole("cell")[column];
}

function page(items: AdminUser[], overrides: { total?: number; offset?: number } = {}) {
  return {
    items,
    total: overrides.total ?? items.length,
    limit: 50,
    offset: overrides.offset ?? 0,
  };
}

function listHandler(items: AdminUser[], overrides: { total?: number } = {}) {
  return http.get(`${base}/admin/users`, () => HttpResponse.json(page(items, overrides)));
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AdminUsers />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("AdminUsers", () => {
  it("renders a row per account with signup, verification and admin columns", async () => {
    server.use(
      listHandler([
        makeUser({ id: "u1", email: "alice@example.com" }),
        makeUser({ id: "u2", email: "bob@example.com", is_admin: true }),
      ]),
    );
    renderPage();

    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();
    const bobRow = screen.getByText("bob@example.com").closest("tr")!;
    expect(within(bobRow).getByText("Admin")).toBeInTheDocument();
    expect(within(bobRow).getByText("Jan 1, 2026")).toBeInTheDocument();
  });

  it("marks an account pending deletion with its purge date under the email", async () => {
    server.use(
      listHandler([
        makeUser({ id: "u1", email: "leaving@example.com", purge_after: "2026-10-01T12:00:00Z" }),
        makeUser({ id: "u2", email: "staying@example.com" }),
      ]),
    );
    renderPage();

    const emailCell = (await screen.findByText("leaving@example.com")).closest("td")!;
    expect(within(emailCell).getByText("Pending deletion, purges Oct 1, 2026")).toBeInTheDocument();
    const stayingRow = screen.getByText("staying@example.com").closest("tr")!;
    expect(within(stayingRow).queryByText(/Pending deletion/)).not.toBeInTheDocument();
  });

  it("adds no action for a pending account and still lets the admin give it a comp", async () => {
    let given = false;
    server.use(
      listHandler([makeUser({ id: "u1", purge_after: "2026-10-01T12:00:00Z" })]),
      http.put(`${base}/admin/users/u1/entitlement`, () => {
        given = true;
        return HttpResponse.json(
          makeComped("2027-09-17T23:59:59Z", {
            id: "u1",
            purge_after: "2026-10-01T12:00:00Z",
          }),
        );
      }),
    );
    renderPage();

    const row = (await screen.findByText("alice@example.com")).closest("tr")!;
    // The row's only controls are the comp ones every account has — no Restore (AM-23).
    expect(
      within(row)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Give"]);
    await userEvent.click(
      within(row).getByRole("button", { name: "Give a comp to alice@example.com" }),
    );
    await waitFor(() => expect(given).toBe(true));
    await waitFor(() =>
      expect(cell("alice@example.com", "Access until")).toHaveTextContent("Until Sep 17, 2027"),
    );
    expect(screen.getByText("Pending deletion, purges Oct 1, 2026")).toBeInTheDocument();
  });

  it("marks an account with no verification timestamp as unverified", async () => {
    server.use(listHandler([makeUser({ email_verified_at: null })]));
    renderPage();
    expect(await screen.findByText("Unverified")).toBeInTheDocument();
  });

  it("renders an account with neither a comp nor a subscription as having no access", async () => {
    server.use(listHandler([makeUser()]));
    renderPage();
    await screen.findByText("alice@example.com");
    expect(cell("alice@example.com", "Comp until")).toHaveTextContent("No comp");
    expect(cell("alice@example.com", "Subscription")).toHaveTextContent(/^none$/);
    expect(cell("alice@example.com", "Access until")).toHaveTextContent("No access");
  });

  it("shows a comp with no subscription as the date access runs to", async () => {
    server.use(listHandler([makeComped("2027-03-01T00:00:00Z")]));
    renderPage();
    await screen.findByText("alice@example.com");
    expect(cell("alice@example.com", "Comp until")).toHaveTextContent("Until Mar 1, 2027");
    expect(cell("alice@example.com", "Subscription")).toHaveTextContent(/^none$/);
    expect(cell("alice@example.com", "Access until")).toHaveTextContent("Until Mar 1, 2027");
  });

  it.each([
    { later: "subscription", comp: "2027-03-01T00:00:00Z", access: "2027-06-15T00:00:00Z" },
    { later: "comp", comp: "2027-06-15T00:00:00Z", access: "2027-06-15T00:00:00Z" },
  ])("shows the later date as access when the $later runs longer", async ({ comp, access }) => {
    server.use(
      listHandler([
        makeUser({
          comp_until: comp,
          entitled_until: access,
          subscription_status: "active",
          subscription_plan: "annual",
        }),
      ]),
    );
    renderPage();
    await screen.findByText("alice@example.com");
    expect(cell("alice@example.com", "Comp until")).toHaveTextContent(
      comp === access ? "Until Jun 15, 2027" : "Until Mar 1, 2027",
    );
    expect(cell("alice@example.com", "Subscription")).toHaveTextContent("active (annual)");
    expect(cell("alice@example.com", "Access until")).toHaveTextContent("Until Jun 15, 2027");
  });

  it("offers no way to end the access of an account that only pays", async () => {
    server.use(
      listHandler([
        makeUser({
          entitled_until: "2027-03-01T00:00:00Z",
          subscription_status: "past_due",
          subscription_plan: "monthly",
        }),
      ]),
    );
    renderPage();
    await screen.findByText("alice@example.com");
    expect(cell("alice@example.com", "Comp until")).toHaveTextContent("No comp");
    expect(cell("alice@example.com", "Subscription")).toHaveTextContent("past_due (monthly)");
    expect(
      screen.getByRole("button", { name: "Give a comp to alice@example.com" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "End the comp for alice@example.com" }),
    ).not.toBeInTheDocument();
  });

  it("renders a lapsed comp as expired rather than dropping the row", async () => {
    server.use(listHandler([makeComped("2026-08-01T00:00:00Z", { email: "lapsed@example.com" })]));
    renderPage();

    // The row survives, and reads as expired — distinguishable from never given, which is
    // the difference between extending a comp and giving one.
    expect(await screen.findByText("lapsed@example.com")).toBeInTheDocument();
    expect(cell("lapsed@example.com", "Comp until")).toHaveTextContent("Expired Aug 1, 2026");
    expect(cell("lapsed@example.com", "Access until")).toHaveTextContent("Expired Aug 1, 2026");
  });

  it("defaults the date picker to one year out", async () => {
    server.use(listHandler([makeUser()]));
    renderPage();
    expect(await screen.findByLabelText("Comp until for alice@example.com")).toHaveValue(
      "2027-09-17",
    );
  });

  it("labels the action Give for an account without a comp", async () => {
    server.use(listHandler([makeUser()]));
    renderPage();
    expect(
      await screen.findByRole("button", { name: "Give a comp to alice@example.com" }),
    ).toBeInTheDocument();
  });

  it("labels the action Extend for an account whose comp is still live", async () => {
    server.use(listHandler([makeComped("2027-03-01T00:00:00Z")]));
    renderPage();
    expect(
      await screen.findByRole("button", { name: "Extend the comp for alice@example.com" }),
    ).toBeInTheDocument();
  });

  it("labels a lapsed comp's action Give, not Extend", async () => {
    server.use(listHandler([makeComped("2026-08-01T00:00:00Z")]));
    renderPage();
    expect(
      await screen.findByRole("button", { name: "Give a comp to alice@example.com" }),
    ).toBeInTheDocument();
  });

  it("PUTs the picked date as an end-of-day UTC instant and re-renders the comped row", async () => {
    let body: unknown = null;
    server.use(
      listHandler([makeUser({ id: "u1" })]),
      http.put(`${base}/admin/users/u1/entitlement`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(makeComped("2027-09-17T23:59:59Z", { id: "u1" }));
      }),
    );
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "Give a comp to alice@example.com" }),
    );

    await waitFor(() => expect(body).toEqual({ comp_until: "2027-09-17T23:59:59Z" }));
    // The mutation's reply is written back into the cached page, so the row updates without
    // a refetch — and the action becomes Extend now that the comp is live.
    await waitFor(() =>
      expect(cell("alice@example.com", "Comp until")).toHaveTextContent("Until Sep 17, 2027"),
    );
    expect(cell("alice@example.com", "Access until")).toHaveTextContent("Until Sep 17, 2027");
    expect(
      screen.getByRole("button", { name: "Extend the comp for alice@example.com" }),
    ).toBeInTheDocument();
  });

  it("sends the edited date rather than the default when the admin picks one", async () => {
    let body: unknown = null;
    server.use(
      listHandler([makeUser({ id: "u1" })]),
      http.put(`${base}/admin/users/u1/entitlement`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(makeComped("2026-12-25T23:59:59Z", { id: "u1" }));
      }),
    );
    renderPage();

    const picker = await screen.findByLabelText("Comp until for alice@example.com");
    await userEvent.clear(picker);
    await userEvent.type(picker, "2026-12-25");
    await userEvent.click(screen.getByRole("button", { name: "Give a comp to alice@example.com" }));

    await waitFor(() => expect(body).toEqual({ comp_until: "2026-12-25T23:59:59Z" }));
  });

  it("offers no End control for an account that has never had a comp", async () => {
    server.use(listHandler([makeUser()]));
    renderPage();
    await screen.findByText("alice@example.com");
    expect(
      screen.queryByRole("button", { name: "End the comp for alice@example.com" }),
    ).not.toBeInTheDocument();
  });

  it("ends the comp only after the confirm is accepted", async () => {
    let ended = false;
    server.use(
      listHandler([makeComped("2027-03-01T00:00:00Z", { id: "u1" })]),
      http.delete(`${base}/admin/users/u1/entitlement`, () => {
        ended = true;
        return HttpResponse.json(makeUser({ id: "u1" }));
      }),
    );
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "End the comp for alice@example.com" }),
    );
    // The dialog is open; nothing has been sent yet.
    expect(ended).toBe(false);

    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("alice@example.com loses access immediately.");
    await userEvent.click(within(dialog).getByRole("button", { name: "End comp" }));

    await waitFor(() => expect(ended).toBe(true));
    expect(await screen.findByText("No access")).toBeInTheDocument();
    expect(cell("alice@example.com", "Comp until")).toHaveTextContent("No comp");
  });

  it("says a comp ended beside a subscription leaves the subscription's access", async () => {
    server.use(
      listHandler([
        makeUser({
          id: "u1",
          comp_until: "2027-06-15T00:00:00Z",
          entitled_until: "2027-06-15T00:00:00Z",
          subscription_status: "active",
          subscription_plan: "monthly",
        }),
      ]),
      http.delete(`${base}/admin/users/u1/entitlement`, () =>
        HttpResponse.json(
          makeUser({
            id: "u1",
            entitled_until: "2027-03-01T00:00:00Z",
            subscription_status: "active",
            subscription_plan: "monthly",
          }),
        ),
      ),
    );
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "End the comp for alice@example.com" }),
    );
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(
      "loses access immediately, unless their subscription still gives it.",
    );
    await userEvent.click(within(dialog).getByRole("button", { name: "End comp" }));

    // Still entitled, by the subscription alone, which is what the row has to explain.
    await waitFor(() =>
      expect(cell("alice@example.com", "Comp until")).toHaveTextContent("No comp"),
    );
    expect(cell("alice@example.com", "Access until")).toHaveTextContent("Until Mar 1, 2027");
  });

  it("does not end the comp when the confirm is cancelled", async () => {
    let ended = false;
    server.use(
      listHandler([makeComped("2027-03-01T00:00:00Z", { id: "u1" })]),
      http.delete(`${base}/admin/users/u1/entitlement`, () => {
        ended = true;
        return HttpResponse.json(makeUser({ id: "u1" }));
      }),
    );
    renderPage();

    await userEvent.click(
      await screen.findByRole("button", { name: "End the comp for alice@example.com" }),
    );
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    expect(ended).toBe(false);
    expect(cell("alice@example.com", "Comp until")).toHaveTextContent("Until Mar 1, 2027");
  });

  it("passes the search box through to the backend as ?q=", async () => {
    const seen: (string | null)[] = [];
    server.use(
      http.get(`${base}/admin/users`, ({ request }) => {
        const q = new URL(request.url).searchParams.get("q");
        seen.push(q);
        return HttpResponse.json(
          page(q ? [makeUser({ id: "u2", email: "bob@example.com" })] : [makeUser()]),
        );
      }),
    );
    renderPage();

    await screen.findByText("alice@example.com");
    await userEvent.type(screen.getByLabelText("Search accounts"), "bob");

    // Debounced: the filter is one request at the end of a pause, not one per keystroke.
    expect(await screen.findByText("bob@example.com")).toBeInTheDocument();
    expect(seen).toEqual([null, "bob"]);
  });

  it("shows a search-specific empty state when nothing matches", async () => {
    server.use(
      http.get(`${base}/admin/users`, ({ request }) =>
        HttpResponse.json(
          new URL(request.url).searchParams.get("q") ? page([]) : page([makeUser()]),
        ),
      ),
    );
    renderPage();

    await screen.findByText("alice@example.com");
    await userEvent.type(screen.getByLabelText("Search accounts"), "zzz");
    expect(await screen.findByText(/no accounts match your search/i)).toBeInTheDocument();
  });

  it("shows the plain empty state when there are no accounts at all", async () => {
    server.use(listHandler([]));
    renderPage();
    expect(await screen.findByText(/no accounts yet/i)).toBeInTheDocument();
  });

  it("shows an error state when the list request fails", async () => {
    server.use(
      http.get(`${base}/admin/users`, () =>
        HttpResponse.json({ detail: "admin_required" }, { status: 403 }),
      ),
    );
    renderPage();
    expect(await screen.findByText(/failed to load accounts/i)).toBeInTheDocument();
  });

  it("pages forward with an offset and reports the window", async () => {
    const offsets: (string | null)[] = [];
    server.use(
      http.get(`${base}/admin/users`, ({ request }) => {
        const offset = new URL(request.url).searchParams.get("offset");
        offsets.push(offset);
        return HttpResponse.json(
          page([makeUser({ id: `u-${offset}`, email: `user-${offset}@example.com` })], {
            total: 60,
          }),
        );
      }),
    );
    renderPage();

    await screen.findByText("user-0@example.com");
    expect(screen.getByText("1–1 of 60")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("user-50@example.com")).toBeInTheDocument();
    expect(offsets).toEqual(["0", "50"]);
  });
});

describe("/admin/users access", () => {
  function renderRoute() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      {
        path: "/admin/users",
        Component: RequireAdmin,
        children: [{ index: true, Component: AdminUsers }],
      },
      { path: "/", Component: () => <div>home feed</div> },
    ]);
    return render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/admin/users"]} />
        </AuthProvider>
      </QueryClientProvider>,
    );
  }

  it("bounces a signed-in non-admin back to the feed", async () => {
    server.use(meHandler({ is_admin: false }), listHandler([makeUser()]));
    renderRoute();
    expect(await screen.findByText("home feed")).toBeInTheDocument();
    expect(screen.queryByText("alice@example.com")).not.toBeInTheDocument();
  });

  it("lets an admin through to the users page", async () => {
    server.use(meHandler({ is_admin: true }), listHandler([makeUser()]));
    renderRoute();
    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();
  });
});
