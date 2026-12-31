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
import { setCsrfToken } from "@/api/client";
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
    // 102 entries: a full first page and a short second one. Rows and the button are found
    // through the DOM and by text: a role query is slow over a hundred-row table.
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
    await userEvent.click(screen.getByText("Show more"));

    await waitFor(() => expect(shown()).toHaveLength(102));
    expect(calls.offsets).toEqual([0, 100]);
    expect(shown().slice(98)).toEqual([
      "person98@example.com",
      "person99@example.com",
      "person100@example.com",
      "person101@example.com",
    ]);
    expect(screen.queryByText("Show more")).not.toBeInTheDocument();
  });
});

describe("AdminWaitlist launch notice", () => {
  const route = `${base}/admin/waitlist/launch-notice`;
  const sendButton = () => screen.getByRole("button", { name: "Send launch notice" });

  beforeEach(() => setCsrfToken("test-csrf"));
  afterEach(() => setCsrfToken(null));

  /** Two entries owed the notice and one already sent it. */
  function threeEntries() {
    return waitlistAdminHandlers([
      makeWaitlistEntry({ id: "e1", email: "alice@example.com" }),
      makeWaitlistEntry({ id: "e2", email: "bob@example.com" }),
      makeWaitlistEntry({
        id: "e3",
        email: "carol@example.com",
        launch_notice_sent_at: "2026-12-20T12:00:00Z",
      }),
    ]);
  }

  async function openConfirm() {
    await userEvent.click(await screen.findByRole("button", { name: "Send launch notice" }));
    return screen.findByRole("dialog");
  }

  async function confirmSend() {
    const send = within(await openConfirm()).getByRole("button", { name: "Send" });
    // Held until the list has been reread for the count.
    await waitFor(() => expect(send).toBeEnabled());
    await userEvent.click(send);
  }

  it("states the unsent count in the confirm step, and cancelling sends nothing", async () => {
    const { handlers, calls } = threeEntries();
    server.use(...handlers);
    renderPage();

    const dialog = await openConfirm();
    expect(dialog).toHaveTextContent("2 entries have not been sent the launch notice.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.noticeCsrf).toEqual([]);
  });

  it("rereads the count when the confirm step opens, so late joiners are in it", async () => {
    const { handlers } = waitlistAdminHandlers([
      makeWaitlistEntry({ launch_notice_sent_at: "2026-12-20T12:00:00Z" }),
    ]);
    server.use(...handlers);
    renderPage();
    await screen.findByText("1 person is waiting.");
    server.use(...threeEntries().handlers);

    const dialog = await openConfirm();

    expect(
      await within(dialog).findByText(/^2 entries have not been sent the launch notice\./),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Send" })).toBeEnabled();
  });

  it("calls the route once with the CSRF header, then shows the counts and the dates", async () => {
    const { handlers, calls } = threeEntries();
    server.use(...handlers);
    renderPage();

    await confirmSend();

    expect(await screen.findByText("2 sent, 0 skipped.")).toBeInTheDocument();
    expect(calls.noticeCsrf).toEqual(["test-csrf"]);
    const alice = rowFor("alice@example.com");
    expect(await within(alice).findByText("Dec 31, 2026")).toBeInTheDocument();
    // Nobody is left to send it to.
    const dialog = await openConfirm();
    expect(dialog).toHaveTextContent("0 entries have not been sent the launch notice.");
    expect(within(dialog).getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("shows the date the notice was sent, and nothing for an entry still owed it", async () => {
    const { handlers } = threeEntries();
    server.use(...handlers);
    renderPage();

    await screen.findByText("3 people are waiting.");
    const cells = (email: string) => within(rowFor(email)).getAllByRole("cell");
    expect(screen.getAllByRole("columnheader")[3]).toHaveTextContent("Notice sent");
    expect(cells("carol@example.com")[3]).toHaveTextContent("Dec 20, 2026");
    expect(cells("alice@example.com")[3]).toBeEmptyDOMElement();
  });

  it("takes a deleted entry off the unsent count only if it was unsent", async () => {
    const { handlers } = threeEntries();
    server.use(...handlers);
    renderPage();
    const remove = async (email: string) => {
      await userEvent.click(await screen.findByRole("button", { name: `Delete ${email}` }));
      const dialog = await screen.findByRole("dialog");
      await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
      await waitFor(() => expect(screen.queryByText(email)).not.toBeInTheDocument());
    };

    await remove("carol@example.com");
    await remove("alice@example.com");

    expect(await openConfirm()).toHaveTextContent("1 entry has not been sent the launch notice.");
  });

  it("disables the button while a send is in flight", async () => {
    let finish = () => {};
    const held = new Promise<void>((resolve) => (finish = resolve));
    const { handlers } = threeEntries();
    server.use(
      http.post(route, async () => {
        await held;
        return HttpResponse.json({ sent: 1, skipped: 1, failed: 0 });
      }),
      ...handlers,
    );
    renderPage();

    await confirmSend();

    expect(await screen.findByRole("button", { name: "Sending…" })).toBeDisabled();
    finish();
    expect(await screen.findByText("1 sent, 1 skipped.")).toBeInTheDocument();
    expect(sendButton()).toBeEnabled();
  });

  it("says failed entries are still owed the notice", async () => {
    const { handlers } = threeEntries();
    server.use(
      http.post(route, () => HttpResponse.json({ sent: 1, skipped: 0, failed: 1 })),
      ...handlers,
    );
    renderPage();

    await confirmSend();

    expect(await screen.findByText(/^1 sent, 0 skipped, 1 failed\./)).toHaveTextContent(
      /still owed the notice/,
    );
  });

  it("says nothing was sent when subscriptions are not on sale", async () => {
    const { handlers } = threeEntries();
    server.use(
      http.post(route, () => HttpResponse.json({ detail: "billing_disabled" }, { status: 404 })),
      ...handlers,
    );
    renderPage();

    await confirmSend();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Nothing was sent: subscriptions are not on sale yet.",
    );
  });

  it("rereads the list after a send whose answer was lost, since part of it may have gone", async () => {
    const { handlers, calls } = threeEntries();
    server.use(
      http.post(route, () => new HttpResponse(null, { status: 504 })),
      ...handlers,
    );
    renderPage();

    await confirmSend();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /some entries may have been mailed/i,
    );
    // The first read, the one the confirm step makes, and the one after the send.
    await waitFor(() => expect(calls.offsets).toEqual([0, 0, 0]));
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
