import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http } from "msw";
import { createRoutesStub } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { toast } from "sonner";
import { followsKey } from "@/api/query-keys";
import { AuthProvider } from "@/components/AuthContext";
import { env } from "@/env";
import type { FollowTarget } from "@/lib/film-entities";
import { followGraphHandlers, makeFollow } from "@/test/msw/follows";
import { meHandler } from "@/test/msw/me";
import { billingOnPolicy } from "@/test/msw/signup-policy";
import { server } from "@/test/msw/server";
import { TitleFollowButton } from "./TitleFollowButton";

const FILM: FollowTarget = {
  entityType: "title",
  entityId: "11111111-1111-4111-8111-111111111111",
  label: "The Odyssey",
};

const people = (count: number) =>
  Array.from({ length: count }, (_, i) => makeFollow({ entity_id: String(i + 1) }));

/** The film page's button, for an account holding `held` follows, once its list has been read.
 *  `posts` counts the follows asked for. */
async function renderButton({ held = 5, entitled = false, limit = 5 } = {}) {
  const graph = followGraphHandlers({ follows: people(held), limit: entitled ? undefined : limit });
  const posts = { count: 0 };
  server.use(
    meHandler({ entitled, follow_limit: entitled ? undefined : limit }),
    // Counts and falls through to the graph's own answer.
    http.post(`${env.apiBaseUrl}/me/follows`, () => {
      posts.count += 1;
    }),
    ...graph.handlers,
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    { path: "/film/:ref", Component: () => <TitleFollowButton target={FILM} /> },
    { path: "/me/follows", Component: () => <h1>Follows page</h1> },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/film/603-the-odyssey"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(qc.getQueryState(followsKey)?.status).toBe("success"));
  return { graph, posts };
}

const followButton = () => screen.findByRole("button", { name: "Follow The Odyssey" });
const prompt = (limit = 5) =>
  screen.findByRole("dialog", { name: `You follow ${limit} of ${limit}.` });

describe("the at-limit prompt (FT-23)", () => {
  it("opens instead of following, with the waitlist while billing is off", async () => {
    const { posts } = await renderButton();

    await userEvent.click(await followButton());

    const dialog = await prompt();
    expect(dialog).toHaveTextContent(
      "A free account follows up to 5 things. Subscribe for unlimited follows, or unfollow one first.",
    );
    expect(
      await within(dialog).findByRole("button", { name: "Tell me when subscriptions open" }),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
    expect(posts.count).toBe(0);

    await userEvent.click(within(dialog).getByRole("link", { name: "See what you follow" }));
    expect(await screen.findByRole("heading", { name: "Follows page" })).toBeInTheDocument();
  });

  it("offers Subscribe while billing is on", async () => {
    server.use(billingOnPolicy());
    await renderButton();

    await userEvent.click(await followButton());

    expect(await within(await prompt()).findByRole("link", { name: "Subscribe" })).toHaveAttribute(
      "href",
      "/subscribe",
    );
  });

  it("reads the limit from the account, and opens above it too", async () => {
    const { posts } = await renderButton({ held: 4, limit: 3 });

    await userEvent.click(await followButton());

    expect(await prompt(3)).toHaveTextContent("A free account follows up to 3 things.");
    expect(posts.count).toBe(0);
  });

  it("gives the focus back to the button when it closes", async () => {
    await renderButton();

    await userEvent.click(await followButton());
    await prompt();
    await userEvent.keyboard("{Escape}");

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(await followButton()).toHaveFocus();
  });

  it("opens on the API's refusal when the cached list is behind, and undoes the follow", async () => {
    const error = vi.spyOn(toast, "error");
    const { graph, posts } = await renderButton({ held: 4 });
    // Followed in another tab since this page read the list.
    graph.follows.push(makeFollow({ entity_id: "5" }));

    await userEvent.click(await followButton());

    const dialog = await prompt();
    expect(posts.count).toBe(1);
    expect(graph.follows).toHaveLength(5);
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(await followButton()).toHaveAttribute("aria-pressed", "false");
    expect(error).not.toHaveBeenCalled();
    error.mockRestore();
  });

  it("opens on the refusal at once, with the button undone, before the list is read again", async () => {
    const { graph } = await renderButton({ held: 4 });
    graph.follows.push(makeFollow({ entity_id: "5" }));
    server.use(
      http.get(`${env.apiBaseUrl}/me/follows`, async () => {
        await delay("infinite");
      }),
    );

    await userEvent.click(await followButton());

    await prompt();
    // `hidden`: the open dialog hides the page behind it from the accessibility tree.
    expect(
      screen.getByRole("button", { name: "Follow The Odyssey", hidden: true }),
    ).toHaveAttribute("aria-pressed", "false");
  });

  it("follows on the next press when the cached list was the one behind", async () => {
    const { graph, posts } = await renderButton();
    // Unfollowed in another tab since this page read the list.
    graph.follows.pop();

    await userEvent.click(await followButton());
    await userEvent.click(within(await prompt()).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(graph.reads.count).toBe(2));
    await userEvent.click(await followButton());

    expect(await screen.findByRole("button", { name: "Unfollow The Odyssey" })).toBeInTheDocument();
    expect(posts.count).toBe(1);
  });

  it("closes once the account turns out to be entitled", async () => {
    await renderButton();
    server.use(meHandler({ entitled: true }));

    await userEvent.click(await followButton());

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(await followButton()).toBeEnabled();
  });

  it("opens for an account whose access lapsed since it was cached", async () => {
    await renderButton({ held: 5, entitled: true });
    await followButton();
    // The comp ended: the API holds the account to the limit, and says so on the next read.
    server.use(meHandler(), ...followGraphHandlers({ follows: people(5), limit: 5 }).handlers);

    await userEvent.click(await followButton());

    expect(await prompt()).toBeInTheDocument();
  });

  it("is never shown to an entitled account, whatever it follows", async () => {
    const { graph } = await renderButton({ held: 12, entitled: true });

    await userEvent.click(await followButton());

    await waitFor(() => expect(graph.follows).toHaveLength(13));
    expect(await screen.findByRole("button", { name: "Unfollow The Odyssey" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("does not stand in the way of an unfollow at the limit", async () => {
    const { graph } = await renderButton({ held: 4 });

    await userEvent.click(await followButton());
    await waitFor(() => expect(graph.follows).toHaveLength(5));
    const unfollow = await screen.findByRole("button", { name: "Unfollow The Odyssey" });
    await waitFor(() => expect(unfollow).toBeEnabled());
    await userEvent.click(unfollow);

    await waitFor(() => expect(graph.follows).toHaveLength(4));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
