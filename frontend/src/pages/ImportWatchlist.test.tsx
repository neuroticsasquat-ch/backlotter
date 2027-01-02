import { beforeEach, describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createRoutesStub, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { RequireEntitled } from "@/components/follow/RequireEntitled";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import {
  activeImportHandler,
  importJobHandlers,
  importUploadFailure,
  makeCandidate,
  makeImportJob,
  makeTmdbJob,
  tmdbCallbackHandler,
} from "@/test/msw/imports";
import { ImportWatchlist } from "./ImportWatchlist";

/** The page plus the query the router is left holding: the TMDB return has to clear it, and
 *  "the token is no longer in the URL" is what stops a reload from spending it again. */
function PageProbe() {
  return (
    <>
      <ImportWatchlist />
      <span data-testid="location-search">{useLocation().search}</span>
    </>
  );
}

type Handlers = Parameters<typeof server.use>;

function renderPage(opts: { entitled?: boolean; entry?: string; extraHandlers?: Handlers } = {}) {
  server.use(
    meHandler({ entitled: opts.entitled ?? true }),
    ...(opts.extraHandlers ?? []),
    activeImportHandler(null).handler,
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  // Behind the same gate `routes.ts` puts it under, so the locked state is the real one.
  const Stub = createRoutesStub([
    { Component: RequireEntitled, children: [{ path: "/me/import", Component: PageProbe }] },
    { path: "/", Component: () => <p>Timeline</p> },
    { path: "/me/follows", Component: () => <p>Follows</p> },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={[opts.entry ?? "/me/import"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const csv = () => new File(["x"], "watchlist.csv", { type: "text/csv" });

const REVIEW = makeImportJob({
  status: "awaiting_review",
  rows_total: 2,
  rows_done: 2,
  watchlist_created: 2,
  candidates: [
    makeCandidate({ film_id: "a", title: "Arrival Two" }),
    makeCandidate({ film_id: "b", title: "Before Dawn" }),
  ],
});

beforeEach(() => localStorage.clear());

describe("ImportWatchlist", () => {
  it("offers both sources under the page's own heading (IO-1, IO-2)", async () => {
    renderPage();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Import a watchlist" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Letterboxd" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "TMDB" })).toBeInTheDocument();
    expect(screen.getByLabelText(/letterboxd export file/i)).toBeInTheDocument();
    // Equal weight: neither source is the other's fallback on this page.
    expect(screen.queryByText(/import from tmdb instead/i)).not.toBeInTheDocument();
  });

  it("sends a TMDB approval out with this page as its return (IO-4)", async () => {
    renderPage();

    expect(await screen.findByRole("link", { name: /connect tmdb/i })).toHaveAttribute(
      "href",
      `${env.apiBaseUrl}/me/import/tmdb/start?from=import`,
    );
  });

  it("shows imports as a locked feature to a free account", async () => {
    renderPage({ entitled: false });

    expect(
      await screen.findByRole("heading", { name: "Imports are part of the subscription" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Import a watchlist" })).not.toBeInTheDocument();
  });

  it("runs an upload through progress and the review list to the result and its links", async () => {
    const jobs = importJobHandlers([makeImportJob({ status: "running" }), REVIEW]);
    renderPage({ extraHandlers: jobs.handlers });

    await userEvent.upload(await screen.findByLabelText(/letterboxd export file/i), csv());

    expect(await screen.findByText("Importing your films…")).toBeInTheDocument();
    const before = await screen.findByRole("checkbox", { name: /before dawn/i }, { timeout: 4000 });
    await userEvent.click(before);
    await userEvent.click(screen.getByRole("button", { name: /^confirm$/i }));

    expect(await screen.findByText(/import finished/i)).toBeInTheDocument();
    expect(screen.getByText(/^1 film followed\.$/i)).toBeInTheDocument();
    expect(jobs.confirmed).toEqual([["a"]]);
    expect(screen.getByRole("link", { name: /go to my timeline/i })).toHaveAttribute("href", "/");
    expect(screen.getByRole("link", { name: /see your follows/i })).toHaveAttribute(
      "href",
      "/me/follows",
    );
    // The sources stay, so another import can be started from here.
    expect(screen.getByLabelText(/letterboxd export file/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /connect tmdb|import again/i })).toBeInTheDocument();
  }, 10_000);

  it("restores an open review list on arrival without starting anything", async () => {
    const jobs = importJobHandlers([REVIEW]);
    renderPage({ extraHandlers: [activeImportHandler(REVIEW).handler, ...jobs.handlers] });

    expect(await screen.findByRole("checkbox", { name: /arrival two/i })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /before dawn/i })).toBeInTheDocument();
    expect(jobs.uploaded).toHaveLength(0);
    expect(screen.queryByRole("link", { name: /go to my timeline/i })).not.toBeInTheDocument();
  });

  it("finishes a TMDB return once, clears the query and shows the job it started", async () => {
    const callback = tmdbCallbackHandler();
    const job = makeTmdbJob({ status: "running", rows_total: 20, rows_done: 5 });
    renderPage({
      entry: "/me/import?tmdb=callback&request_token=rt-123&approved=true",
      extraHandlers: [callback.handler, ...importJobHandlers([job]).handlers],
    });

    expect(await screen.findByText(/5 of 20 films read/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("location-search")).toHaveTextContent(""));
    expect(callback.posted).toEqual([{ request_token: "rt-123", approved: true }]);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  // The token is spent on first use, so a reload of whatever URL the return left behind must
  // not post it again: the page is mounted a second time at exactly that URL.
  it("does not post again when the page is reloaded after a return", async () => {
    const callback = tmdbCallbackHandler();
    const jobs = importJobHandlers([makeTmdbJob({ status: "running" })]);
    renderPage({
      entry: "/me/import?tmdb=callback&request_token=rt-123&approved=true",
      extraHandlers: [callback.handler, ...jobs.handlers],
    });
    await waitFor(() => expect(callback.posted).toHaveLength(1));
    await waitFor(() => expect(screen.getByTestId("location-search")).toHaveTextContent(""));
    const left = screen.getByTestId("location-search").textContent ?? "";

    cleanup();
    renderPage({ entry: `/me/import${left}`, extraHandlers: [callback.handler, ...jobs.handlers] });

    await screen.findByRole("heading", { name: "Import a watchlist" });
    expect(callback.posted).toHaveLength(1);
  });

  it("says an open import blocks a second upload (IO-2)", async () => {
    renderPage({ extraHandlers: [importUploadFailure(409, "import_already_running")] });

    await userEvent.upload(await screen.findByLabelText(/letterboxd export file/i), csv());

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /one of your imports is still running/i,
    );
  });

  it("posts nothing on an ordinary visit", async () => {
    const callback = tmdbCallbackHandler();
    renderPage({ extraHandlers: [callback.handler] });

    await screen.findByRole("heading", { name: "Import a watchlist" });
    expect(callback.posted).toHaveLength(0);
  });
});
