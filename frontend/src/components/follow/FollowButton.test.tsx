import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { createRoutesStub } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { server } from "@/test/msw/server";
import { env } from "@/env";
import { meHandler } from "@/test/msw/me";
import { followGraphHandlers, makeFollow } from "@/test/msw/follows";
import { AuthProvider } from "@/components/AuthContext";
import type { FollowTarget } from "@/lib/film-entities";
import type { AuthedUser } from "@/api/types";
import { writeTimelineHint } from "@/lib/timeline-hint";
import { FollowButton } from "./FollowButton";

const TARGET: FollowTarget = {
  entityType: "person",
  entityId: "505710",
  label: "Christopher Nolan",
};

function renderButton(target: FollowTarget = TARGET) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    { path: "/film/:ref", Component: () => <FollowButton target={target} /> },
    { path: "/signup", Component: () => <p>Signup page</p> },
  ]);
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={["/film/603-the-odyssey"]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const follow = () => screen.findByRole("button", { name: /follow christopher nolan/i });

describe("FollowButton", () => {
  describe("signed out", () => {
    it("links the button to signup, with the way back to the page it is on (FT-18)", async () => {
      // The default /me handler answers 401.
      renderButton();
      const link = await screen.findByRole("link", {
        name: /sign up to follow christopher nolan/i,
      });
      expect(link).toHaveTextContent("Follow");
      expect(link).toHaveAttribute("href", "/signup?next=%2Ffilm%2F603-the-odyssey");
    });
  });

  describe("with the timeline hint while /me is in flight", () => {
    it("keeps its signed-out form: the hint predicts, it does not sign anyone in", async () => {
      // `hinted` is a home-page and nav state only (NEU-1468, D-1468.5); a live follow control
      // on a prediction would be a button that 401s.
      writeTimelineHint({ email_verified: true } as AuthedUser);
      server.use(
        http.get(`${env.apiBaseUrl}/me`, async () => {
          await delay(100);
          return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
        }),
      );
      renderButton();

      // Synchronous on purpose: the window under test closes when `/me` answers.
      expect(
        screen.getByRole("link", { name: /sign up to follow christopher nolan/i }),
      ).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /follow christopher nolan/i })).toBeNull();
    });
  });

  describe("signed in with an unverified address (FT-20)", () => {
    function renderUnverified(entitled = false) {
      const graph = followGraphHandlers();
      const resends: unknown[] = [];
      server.use(
        meHandler({ email: "new@example.com", email_verified: false, entitled }),
        http.post(`${env.apiBaseUrl}/auth/verify/request`, async ({ request }) => {
          resends.push(await request.json());
          return new HttpResponse(null, { status: 202 });
        }),
        ...graph.handlers,
      );
      renderButton();
      return { graph, resends };
    }

    it.each([false, true])(
      "opens the prompt instead of following, entitled: %s",
      async (entitled) => {
        const { graph } = renderUnverified(entitled);

        await userEvent.click(await follow());

        const prompt = await screen.findByRole("dialog", { name: "Confirm your email to follow" });
        expect(prompt).toHaveTextContent(
          "We sent a link to new@example.com. Open it and you can follow films, people, studios and franchises.",
        );
        expect(graph.follows).toEqual([]);
      },
    );

    it("sends the link again, carrying the page to come back to", async () => {
      const { resends } = renderUnverified();

      await userEvent.click(await follow());
      await userEvent.click(await screen.findByRole("button", { name: "Send the link again" }));

      expect(await screen.findByText(/^Sent\. Check new@example\.com/)).toBeInTheDocument();
      expect(resends).toEqual([{ email: "new@example.com", next: "/film/603-the-odyssey" }]);
    });

    it("follows once the reader comes back to the tab with the address confirmed elsewhere", async () => {
      const { graph } = renderUnverified();
      await userEvent.click(await follow());
      await screen.findByRole("dialog", { name: "Confirm your email to follow" });

      server.use(meHandler({ email_verified: true }));
      document.dispatchEvent(new Event("visibilitychange", { bubbles: true }));

      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
      await userEvent.click(await follow());
      await waitFor(() => expect(graph.follows).toHaveLength(1));
    });

    it("says so when the link could not be sent, and lets the reader try again", async () => {
      renderUnverified();
      server.use(http.post(`${env.apiBaseUrl}/auth/verify/request`, () => HttpResponse.error()));

      await userEvent.click(await follow());
      await userEvent.click(await screen.findByRole("button", { name: "Send the link again" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't send/i);
      expect(screen.getByRole("button", { name: "Send the link again" })).toBeEnabled();
    });
  });

  it("follows and unfollows for a free account", async () => {
    const graph = followGraphHandlers();
    server.use(meHandler({ entitled: false }), ...graph.handlers);
    renderButton();

    await userEvent.click(await follow());
    await userEvent.click(
      await screen.findByRole("button", { name: /unfollow christopher nolan/i }),
    );

    await waitFor(() => expect(graph.follows).toEqual([]));
    expect(await follow()).toHaveAttribute("aria-pressed", "false");
  });

  describe("signed in with a grant", () => {
    it("follows on click and flips to Following", async () => {
      const graph = followGraphHandlers();
      server.use(meHandler({ entitled: true }), ...graph.handlers);
      renderButton();

      await userEvent.click(await follow());

      expect(
        await screen.findByRole("button", { name: /unfollow christopher nolan/i }),
      ).toHaveAttribute("aria-pressed", "true");
      expect(graph.follows).toEqual([
        expect.objectContaining({ entity_type: "person", entity_id: "505710" }),
      ]);
    });

    it("unfollows a target the user already follows", async () => {
      const graph = followGraphHandlers({
        follows: [makeFollow({ entity_id: "505710", name: "Denis Villeneuve" })],
      });
      server.use(meHandler({ entitled: true }), ...graph.handlers);
      renderButton();

      await userEvent.click(await screen.findByRole("button", { name: /unfollow/i }));

      expect(await follow()).toHaveAttribute("aria-pressed", "false");
      expect(graph.follows).toEqual([]);
    });

    it("keeps each button's state its own when a neighbouring write fails", async () => {
      // A film page carries a dozen of these, and the rollback undoes the one entity that
      // failed rather than restoring a snapshot of the whole list. The end state here is the
      // server's either way — the snapshot's damage is a flicker, not a lasting wrong answer —
      // so this pins the behaviour a reader would check by hand: one failure, one button moved.
      // Registered ahead of the stateful handlers: it fails the second entity and, for the
      // first, stalls and then falls through to the real one, so the two writes overlap.
      const graph = followGraphHandlers();
      server.use(
        meHandler({ entitled: true }),
        http.post(`${env.apiBaseUrl}/me/follows`, async ({ request }) => {
          const body = (await request.clone().json()) as { entity_id: string };
          if (body.entity_id === "2") return HttpResponse.error();
          await delay(20);
          return undefined;
        }),
        ...graph.handlers,
      );

      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const Stub = createRoutesStub([
        {
          path: "/film/:ref",
          Component: () => (
            <>
              <FollowButton target={{ entityType: "person", entityId: "1", label: "Kept" }} />
              <FollowButton target={{ entityType: "person", entityId: "2", label: "Failed" }} />
            </>
          ),
        },
      ]);
      render(
        <QueryClientProvider client={qc}>
          <AuthProvider>
            <Stub initialEntries={["/film/603-the-odyssey"]} />
          </AuthProvider>
        </QueryClientProvider>,
      );

      await userEvent.click(await screen.findByRole("button", { name: /^follow kept$/i }));
      await userEvent.click(screen.getByRole("button", { name: /^follow failed$/i }));

      expect(await screen.findByRole("button", { name: /^unfollow kept$/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /^follow failed$/i })).toBeInTheDocument();
      expect(graph.follows).toEqual([expect.objectContaining({ entity_id: "1" })]);
    });
  });
});
