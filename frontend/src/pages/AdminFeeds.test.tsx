import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoutesStub } from "react-router";
import { toast } from "sonner";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { feedsHandler, makeFeed } from "@/test/msw/feeds";
import { env } from "@/env";
import { AuthProvider } from "@/components/AuthContext";
import RequireAdmin from "@/components/RequireAdmin";
import { AdminFeeds } from "./AdminFeeds";

const base = env.apiBaseUrl;

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AdminFeeds />
    </QueryClientProvider>,
  );
}

function rowFor(name: string) {
  const cell = screen.getByRole("cell", { name });
  return within(cell.closest("tr") as HTMLElement);
}

/** A promise a handler can wait on, so a test can look at the page while the request is open. */
function gate() {
  let open!: () => void;
  const promise = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { promise, open };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AdminFeeds", () => {
  it("renders every column of a feed", async () => {
    // Relative to now: a fixed date reads "last month" once it is 30 days old.
    const twoHoursAgo = new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();
    server.use(
      feedsHandler([
        makeFeed({
          id: "a",
          name: "Deadline",
          url: "https://deadline.com/feed/",
          last_fetched_at: twoHoursAgo,
          last_succeeded_at: twoHoursAgo,
          story_count: 12,
        }),
        makeFeed({
          id: "b",
          name: "Variety",
          url: "https://variety.com/feed/",
          enabled: false,
          last_fetch_status: "failed",
          last_fetch_error: "HTTP 503",
          last_succeeded_at: null,
        }),
      ]),
    );
    renderPage();

    await screen.findByRole("cell", { name: "Deadline" });
    const headers = screen.getAllByRole("columnheader").map((h) => h.textContent);
    expect(headers).toEqual([
      "Name",
      "URL",
      "Enabled",
      "Last fetch",
      "Last success",
      "Stories",
      "Actions",
    ]);

    const deadline = rowFor("Deadline");
    expect(deadline.getByText("https://deadline.com/feed/")).toBeInTheDocument();
    expect(deadline.getByRole("checkbox", { name: "Enabled for Deadline" })).toBeChecked();
    expect(deadline.getByText("ok")).toBeInTheDocument();
    expect(deadline.getAllByText("2 hours ago")).toHaveLength(2);
    expect(deadline.getByText("12")).toBeInTheDocument();
    expect(deadline.getByRole("button", { name: "Edit Deadline" })).toBeEnabled();

    const variety = rowFor("Variety");
    expect(variety.getByRole("checkbox", { name: "Enabled for Variety" })).not.toBeChecked();
    expect(variety.getByText("failed")).toBeInTheDocument();
    expect(variety.getByText("HTTP 503")).toBeInTheDocument();
    expect(variety.getByText("Never")).toBeInTheDocument();
  });

  it("says so when there are no feeds", async () => {
    server.use(feedsHandler([]));
    renderPage();
    expect(await screen.findByText("No feeds yet.")).toBeInTheDocument();
  });

  it("shows an error when the list fails to load", async () => {
    server.use(
      http.get(`${base}/admin/feeds`, () => HttpResponse.json({ detail: "boom" }, { status: 500 })),
    );
    renderPage();
    expect(await screen.findByText(/failed to load feeds/i)).toBeInTheDocument();
  });

  it("shows Checking feed… while an add is pending, then the new row", async () => {
    const pending = gate();
    let body: unknown = null;
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline" })]),
      http.post(`${base}/admin/feeds`, async ({ request }) => {
        body = await request.json();
        await pending.promise;
        return HttpResponse.json(
          makeFeed({
            id: "c",
            name: "IndieWire",
            url: "https://www.indiewire.com/feed/",
            last_fetched_at: null,
            last_fetch_status: null,
            last_succeeded_at: null,
          }),
          { status: 201 },
        );
      }),
    );
    renderPage();
    await screen.findByRole("cell", { name: "Deadline" });

    const add = within(screen.getByRole("region", { name: "Add a feed" }));
    await userEvent.type(add.getByLabelText("Name"), "IndieWire");
    await userEvent.type(add.getByLabelText("URL"), "https://www.indiewire.com/feed/");
    await userEvent.click(add.getByRole("button", { name: "Add feed" }));

    expect(await add.findByRole("button", { name: "Checking feed…" })).toBeDisabled();
    expect(body).toEqual({ name: "IndieWire", url: "https://www.indiewire.com/feed/" });

    pending.open();
    expect(await screen.findByRole("cell", { name: "IndieWire" })).toBeInTheDocument();
    // The form is emptied for the next one.
    expect(add.getByLabelText("Name")).toHaveValue("");
  });

  it("shows a failed check's reason beside the URL and adds no row", async () => {
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline" })]),
      http.post(`${base}/admin/feeds`, () =>
        HttpResponse.json(
          { detail: { code: "feed_check_failed", reason: "HTTP 403" } },
          { status: 422 },
        ),
      ),
    );
    renderPage();
    await screen.findByRole("cell", { name: "Deadline" });

    const add = within(screen.getByRole("region", { name: "Add a feed" }));
    await userEvent.type(add.getByLabelText("Name"), "Blocked");
    await userEvent.type(add.getByLabelText("URL"), "https://blocked.example/feed/");
    await userEvent.click(add.getByRole("button", { name: "Add feed" }));

    expect(await add.findByText("HTTP 403")).toBeInTheDocument();
    expect(add.getByLabelText("URL")).toHaveAccessibleDescription("HTTP 403");
    // What was typed stays, to be fixed.
    expect(add.getByLabelText("URL")).toHaveValue("https://blocked.example/feed/");
    expect(screen.queryByRole("cell", { name: "Blocked" })).not.toBeInTheDocument();
  });

  it("shows a taken name beside the name field", async () => {
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline" })]),
      http.post(`${base}/admin/feeds`, () =>
        HttpResponse.json({ detail: "feed_name_taken" }, { status: 409 }),
      ),
    );
    renderPage();
    await screen.findByRole("cell", { name: "Deadline" });

    const add = within(screen.getByRole("region", { name: "Add a feed" }));
    await userEvent.type(add.getByLabelText("Name"), "Deadline");
    await userEvent.type(add.getByLabelText("URL"), "https://other.example/feed/");
    await userEvent.click(add.getByRole("button", { name: "Add feed" }));

    expect(await add.findByText("Another feed already has this name.")).toBeInTheDocument();
    expect(add.getByLabelText("Name")).toHaveAccessibleDescription(
      "Another feed already has this name.",
    );
  });

  it("toggles enabled at once and sends only enabled", async () => {
    const pending = gate();
    let body: unknown = null;
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline", enabled: true })]),
      http.patch(`${base}/admin/feeds/a`, async ({ request }) => {
        body = await request.json();
        await pending.promise;
        return HttpResponse.json(makeFeed({ id: "a", name: "Deadline", enabled: false }));
      }),
    );
    renderPage();
    const toggle = await screen.findByRole("checkbox", { name: "Enabled for Deadline" });
    await userEvent.click(toggle);

    // Flipped before the server has answered.
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(body).toEqual({ enabled: false });
    pending.open();
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).not.toBeChecked();
  });

  it("rolls the toggle back with a toast when the request fails", async () => {
    const error = vi.spyOn(toast, "error");
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline", enabled: true })]),
      http.patch(`${base}/admin/feeds/a`, () =>
        HttpResponse.json({ detail: "boom" }, { status: 500 }),
      ),
    );
    renderPage();
    const toggle = await screen.findByRole("checkbox", { name: "Enabled for Deadline" });
    await userEvent.click(toggle);

    await waitFor(() => expect(error).toHaveBeenCalledWith("boom"));
    expect(toggle).toBeChecked();
  });

  it("edits a name alone without sending the URL", async () => {
    let body: unknown = null;
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline" })]),
      http.patch(`${base}/admin/feeds/a`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(makeFeed({ id: "a", name: "Deadline Hollywood" }));
      }),
    );
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Edit Deadline" }));

    const name = screen.getByDisplayValue("Deadline");
    await userEvent.clear(name);
    await userEvent.type(name, "Deadline Hollywood");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("cell", { name: "Deadline Hollywood" })).toBeInTheDocument();
    expect(body).toEqual({ name: "Deadline Hollywood" });
  });

  it("shows a failed check's reason when an edit changes the URL", async () => {
    let body: unknown = null;
    server.use(
      feedsHandler([makeFeed({ id: "a", name: "Deadline" })]),
      http.patch(`${base}/admin/feeds/a`, async ({ request }) => {
        body = await request.json();
        return HttpResponse.json(
          { detail: { code: "feed_check_failed", reason: "not a feed" } },
          { status: 422 },
        );
      }),
    );
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Edit Deadline" }));

    const url = screen.getByDisplayValue("https://deadline.com/feed/");
    await userEvent.clear(url);
    await userEvent.type(url, "https://deadline.com/");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("not a feed")).toBeInTheDocument();
    expect(body).toEqual({ url: "https://deadline.com/" });
    // Still editing, with the change kept.
    expect(screen.getByDisplayValue("https://deadline.com/")).toBeInTheDocument();
  });

  it("disables Delete with the reason on a feed with stories", async () => {
    server.use(feedsHandler([makeFeed({ id: "a", name: "Deadline", story_count: 3 })]));
    renderPage();
    const del = await screen.findByRole("button", { name: "Delete Deadline" });
    expect(del).toBeDisabled();
    expect(del).toHaveAccessibleDescription(
      "Has stories, so it cannot be deleted. Disable it instead.",
    );
  });

  it("deletes a feed with no stories after confirming", async () => {
    let deleted = false;
    server.use(
      feedsHandler([
        makeFeed({ id: "a", name: "Deadline", story_count: 0 }),
        makeFeed({ id: "b", name: "Variety", story_count: 5 }),
      ]),
      http.delete(`${base}/admin/feeds/a`, () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Delete Deadline" }));
    await userEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }),
    );

    await waitFor(() =>
      expect(screen.queryByRole("cell", { name: "Deadline" })).not.toBeInTheDocument(),
    );
    expect(deleted).toBe(true);
    expect(screen.getByRole("cell", { name: "Variety" })).toBeInTheDocument();
  });
});

describe("AdminFeeds refused delete", () => {
  it("toasts and rereads the list when stories arrived before the delete", async () => {
    const error = vi.spyOn(toast, "error");
    let reads = 0;
    server.use(
      http.get(`${base}/admin/feeds`, () => {
        reads += 1;
        return HttpResponse.json([
          makeFeed({ id: "a", name: "Deadline", story_count: reads === 1 ? 0 : 2 }),
        ]);
      }),
      http.delete(`${base}/admin/feeds/a`, () =>
        HttpResponse.json({ detail: "feed_has_stories" }, { status: 409 }),
      ),
    );
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Delete Deadline" }));
    await userEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Delete" }),
    );

    await waitFor(() =>
      expect(error).toHaveBeenCalledWith(
        "This feed has stories, so it cannot be deleted. Disable it instead.",
      ),
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Delete Deadline" })).toBeDisabled(),
    );
  });
});

describe("AdminFeeds behind RequireAdmin", () => {
  function renderRoute() {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const Stub = createRoutesStub([
      {
        path: "/admin/feeds",
        Component: RequireAdmin,
        children: [{ index: true, Component: AdminFeeds }],
      },
      { path: "/", Component: () => <div>home feed</div> },
    ]);
    return render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <Stub initialEntries={["/admin/feeds"]} />
        </AuthProvider>
      </QueryClientProvider>,
    );
  }

  it("bounces a signed-in non-admin back to the feed", async () => {
    server.use(meHandler({ is_admin: false }), feedsHandler([makeFeed({ name: "Deadline" })]));
    renderRoute();
    expect(await screen.findByText("home feed")).toBeInTheDocument();
    expect(screen.queryByText("Deadline")).not.toBeInTheDocument();
  });

  it("lets an admin through to the feeds page", async () => {
    server.use(meHandler({ is_admin: true }), feedsHandler([makeFeed({ name: "Deadline" })]));
    renderRoute();
    expect(await screen.findByRole("cell", { name: "Deadline" })).toBeInTheDocument();
  });
});
