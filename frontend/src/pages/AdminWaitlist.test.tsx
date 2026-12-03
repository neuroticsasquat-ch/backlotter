import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoutesStub } from "react-router";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { invitesHandler } from "@/test/msw/invites";
import { makeWaitlistEntry, waitlistAdminHandlers } from "@/test/msw/waitlist-admin";
import { env } from "@/env";
import { AuthProvider } from "@/components/AuthContext";
import RequireAdmin from "@/components/RequireAdmin";
import { AdminLayout } from "@/components/layout/AdminLayout";
import { AdminInvites } from "./AdminInvites";
import { AdminWaitlist } from "./AdminWaitlist";

const base = env.apiBaseUrl;

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AdminWaitlist />
    </QueryClientProvider>,
  );
}

function rowFor(email: string) {
  return screen.getByText(email).closest("tr")!;
}

function addresses() {
  return screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("cell")[0].textContent);
}

let writeText: ReturnType<typeof vi.fn>;

beforeEach(() => {
  writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText },
    configurable: true,
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AdminWaitlist", () => {
  it("renders the count sentence and one row per entry", async () => {
    const { handlers } = waitlistAdminHandlers([
      makeWaitlistEntry({ id: "e1", email: "alice@example.com" }),
      makeWaitlistEntry({
        id: "e2",
        email: "bob@example.com",
        user_id: "u2",
        joined_at: "2026-11-28T09:00:00Z",
      }),
    ]);
    server.use(...handlers);
    renderPage();

    expect(await screen.findByText("2 people are waiting.")).toBeInTheDocument();
    expect(addresses()).toEqual(["alice@example.com", "bob@example.com"]);
    const bob = rowFor("bob@example.com");
    expect(within(bob).getByText("Nov 28, 2026")).toBeInTheDocument();
    expect(within(bob).getByText("Has an account")).toBeInTheDocument();
    expect(within(rowFor("alice@example.com")).queryByText("Has an account")).toBeNull();
  });

  it("says one person is waiting in the singular", async () => {
    const { handlers } = waitlistAdminHandlers([makeWaitlistEntry()]);
    server.use(...handlers);
    renderPage();
    expect(await screen.findByText("1 person is waiting.")).toBeInTheDocument();
  });

  it("replaces the table with the empty state when nobody is waiting", async () => {
    const { handlers } = waitlistAdminHandlers([]);
    server.use(...handlers);
    renderPage();
    expect(await screen.findByText("Nobody is waiting yet.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows an error state when the list request fails", async () => {
    server.use(
      http.get(`${base}/admin/waitlist`, () =>
        HttpResponse.json({ detail: "admin_required" }, { status: 403 }),
      ),
    );
    renderPage();
    expect(await screen.findByText(/failed to load the waitlist/i)).toBeInTheDocument();
  });

  it("deletes an entry once Delete is confirmed, and the row disappears", async () => {
    const { handlers, calls } = waitlistAdminHandlers([
      makeWaitlistEntry({ id: "e1", email: "alice@example.com" }),
      makeWaitlistEntry({ id: "e2", email: "bob@example.com" }),
    ]);
    server.use(...handlers);
    renderPage();

    await screen.findByText("2 people are waiting.");
    await userEvent.click(screen.getByRole("button", { name: "Delete alice@example.com" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(screen.queryByText("alice@example.com")).not.toBeInTheDocument());
    expect(calls.deleted).toEqual(["e1"]);
    expect(addresses()).toEqual(["bob@example.com"]);
    expect(screen.getByText("1 person is waiting.")).toBeInTheDocument();
  });

  it("deletes nothing when the confirm is cancelled", async () => {
    const { handlers, calls } = waitlistAdminHandlers([makeWaitlistEntry({ id: "e1" })]);
    server.use(...handlers);
    renderPage();

    await screen.findByText("1 person is waiting.");
    await userEvent.click(screen.getByRole("button", { name: "Delete alice@example.com" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.deleted).toEqual([]);
    expect(screen.getByText("alice@example.com")).toBeInTheDocument();
  });

  it("mints an invite hinted to the row's address, then offers Copy for it", async () => {
    const { handlers, calls } = waitlistAdminHandlers([
      makeWaitlistEntry({ id: "e1", email: "alice+films@example.com" }),
    ]);
    server.use(...handlers);
    renderPage();

    await screen.findByText("1 person is waiting.");
    await userEvent.click(
      screen.getByRole("button", { name: "Mint invite for alice+films@example.com" }),
    );

    await waitFor(() => expect(calls.minted).toEqual([{ email_hint: "alice+films@example.com" }]));
    const row = rowFor("alice+films@example.com");
    await userEvent.click(await within(row).findByRole("button", { name: /copy link/i }));
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/signup?invite=fresh&email=alice%2Bfilms%40example.com`,
    );
    expect(await within(row).findByText("Copied.")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /mint invite/i })).not.toBeInTheDocument();
    // Minting neither removes nor marks the entry.
    expect(screen.getByText("1 person is waiting.")).toBeInTheDocument();
  });

  it("offers Copy, not Mint, once /admin/invites mints a code for the row's address", async () => {
    const { handlers } = waitlistAdminHandlers([makeWaitlistEntry({ email: "alice@example.com" })]);
    server.use(...handlers, invitesHandler([]));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AdminInvites />
        <AdminWaitlist />
      </QueryClientProvider>,
    );

    await screen.findByText("1 person is waiting.");
    await userEvent.type(screen.getByLabelText("Email (optional)"), "alice@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Mint invite" }));

    // The address is on both pages; the waitlist row is the one with the Delete.
    const row = screen.getByRole("button", { name: "Delete alice@example.com" }).closest("tr")!;
    expect(await within(row).findByRole("button", { name: "Copy link for fresh" })).toBeVisible();
    expect(within(row).queryByRole("button", { name: /mint invite/i })).not.toBeInTheDocument();
  });

  it("offers Copy without minting for a row whose invite is already outstanding", async () => {
    const { handlers, calls } = waitlistAdminHandlers([
      makeWaitlistEntry({ email: "alice@example.com", outstanding_invite_code: "earlier" }),
    ]);
    server.use(...handlers);
    renderPage();

    await screen.findByText("1 person is waiting.");
    const row = rowFor("alice@example.com");
    expect(within(row).queryByRole("button", { name: /mint invite/i })).not.toBeInTheDocument();
    await userEvent.click(within(row).getByRole("button", { name: "Copy link for earlier" }));
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/signup?invite=earlier&email=alice%40example.com`,
    );
    expect(calls.minted).toEqual([]);
  });

  it("offers neither Mint nor Copy for a row that has an account", async () => {
    const { handlers } = waitlistAdminHandlers([
      makeWaitlistEntry({ user_id: "u1", outstanding_invite_code: "stale" }),
    ]);
    server.use(...handlers);
    renderPage();

    await screen.findByText("1 person is waiting.");
    const row = rowFor("alice@example.com");
    expect(within(row).queryByRole("button", { name: /mint invite/i })).not.toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /copy link/i })).not.toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Delete alice@example.com" })).toBeVisible();
  });

  it("shows the link in a selectable field with an alert when the clipboard refuses", async () => {
    writeText.mockRejectedValue(new Error("denied"));
    const { handlers } = waitlistAdminHandlers([
      makeWaitlistEntry({ outstanding_invite_code: "c1" }),
    ]);
    server.use(...handlers);
    renderPage();

    await screen.findByText("1 person is waiting.");
    await userEvent.click(screen.getByRole("button", { name: "Copy link for c1" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/could not reach your clipboard/i);
    expect(screen.getByLabelText("Link for c1")).toHaveValue(
      `${window.location.origin}/signup?invite=c1&email=alice%40example.com`,
    );
  });

  it("loads the next 100 by offset on Show more and appends them", async () => {
    // 102 entries: a full first page and a short second one. Rows are counted through the DOM
    // rather than role queries, which are slow over a hundred-row table.
    const entries = Array.from({ length: 102 }, (_, i) =>
      makeWaitlistEntry({ id: `e${i}`, email: `person${i}@example.com` }),
    );
    const { handlers, calls } = waitlistAdminHandlers(entries);
    server.use(...handlers);
    const { container } = renderPage();
    const shown = () =>
      Array.from(container.querySelectorAll("tbody tr"), (row) => row.firstChild?.textContent);

    expect(await screen.findByText("102 people are waiting.")).toBeInTheDocument();
    expect(shown()).toHaveLength(100);
    await userEvent.click(screen.getByRole("button", { name: "Show more" }));

    await waitFor(() => expect(shown()).toHaveLength(102));
    expect(calls.offsets).toEqual([0, 100]);
    expect(shown().slice(98)).toEqual([
      "person98@example.com",
      "person99@example.com",
      "person100@example.com",
      "person101@example.com",
    ]);
    expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
  });
});

describe("/admin/waitlist access", () => {
  function renderRoute() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      {
        path: "/admin",
        Component: RequireAdmin,
        children: [
          {
            Component: AdminLayout,
            children: [{ path: "waitlist", Component: AdminWaitlist }],
          },
        ],
      },
      { path: "/", Component: () => <div>home feed</div> },
    ]);
    return render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/admin/waitlist"]} />
        </AuthProvider>
      </QueryClientProvider>,
    );
  }

  it("bounces a signed-in non-admin back to the feed", async () => {
    const { handlers } = waitlistAdminHandlers([makeWaitlistEntry()]);
    server.use(meHandler({ is_admin: false }), ...handlers);
    renderRoute();
    expect(await screen.findByText("home feed")).toBeInTheDocument();
    expect(screen.queryByText("alice@example.com")).not.toBeInTheDocument();
  });

  it("lets an admin through, with Waitlist in the admin nav right after Invites", async () => {
    const { handlers } = waitlistAdminHandlers([makeWaitlistEntry()]);
    server.use(meHandler({ is_admin: true }), ...handlers);
    renderRoute();

    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Admin navigation" });
    const labels = within(nav)
      .getAllByRole("link")
      .map((link) => link.textContent);
    expect(labels.indexOf("Waitlist")).toBe(labels.indexOf("Invites") + 1);
    expect(within(nav).getByRole("link", { name: "Waitlist" })).toHaveAttribute(
      "href",
      "/admin/waitlist",
    );
  });
});
