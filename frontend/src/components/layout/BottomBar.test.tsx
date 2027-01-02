import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { delay, http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";
import { AuthProviders } from "@/test/auth-providers";
import { server } from "@/test/msw/server";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import { BottomBar } from "@/components/layout/BottomBar";
import { useAuth } from "@/components/AuthContext";
import { env } from "@/env";
import type { AuthedUser } from "@/api/types";
import { writeTimelineHint } from "@/lib/timeline-hint";

/** Shows the account's name once `/me` has answered with one, so a test can wait for that. */
function SignedInProbe() {
  const { user } = useAuth();
  return user ? <p>signed in as {user.display_name}</p> : null;
}

function renderBar(path = "/") {
  return render(
    <AuthProviders>
      <MemoryRouter initialEntries={[path]}>
        <SignedInProbe />
        <BottomBar />
      </MemoryRouter>
    </AuthProviders>,
  );
}

const bar = () => screen.getByRole("navigation", { name: /mobile navigation/i });

/** The bar's items in order, by name: the page links, then the Search button. */
const items = () =>
  within(bar())
    .getAllByRole("listitem")
    .map((li) => li.querySelector("a, button")?.textContent);

/** The names of the items marked as the current page. */
const current = () =>
  within(bar())
    .queryAllByRole("link")
    .filter((a) => a.getAttribute("aria-current") === "page")
    .map((a) => a.textContent);

describe("BottomBar — its items (NEU-3079, D-1)", () => {
  it("has Updates, Calendar and Search for a signed-out visitor", () => {
    server.use(unauthMeHandler());
    renderBar();
    expect(items()).toEqual(["Updates", "Calendar", "Search"]);
  });

  it("has the same for an account with an unverified address", async () => {
    server.use(meHandler({ email_verified: false }));
    renderBar();
    await screen.findByText(/signed in as/);
    expect(items()).toEqual(["Updates", "Calendar", "Search"]);
  });

  it.each([
    ["a free account", false],
    ["an entitled account", true],
  ])("has My feed, All updates, Calendar and Search for %s", async (_, entitled) => {
    server.use(meHandler({ entitled }));
    renderBar();
    await screen.findByRole("link", { name: /^my feed$/i });
    expect(items()).toEqual(["My feed", "All updates", "Calendar", "Search"]);
    expect(within(bar()).getByRole("link", { name: /^calendar$/i })).toHaveAttribute(
      "href",
      "/calendar/my-films",
    );
  });

  it("has the four from the start under the timeline hint", () => {
    writeTimelineHint({ email_verified: true } as AuthedUser);
    server.use(
      http.get(`${env.apiBaseUrl}/me`, async () => {
        await delay(100);
        return HttpResponse.json({ detail: "auth_required" }, { status: 401 });
      }),
    );
    renderBar();
    expect(items()).toEqual(["My feed", "All updates", "Calendar", "Search"]);
  });

  it("links the pages and makes Search a button, with every icon hidden", () => {
    server.use(unauthMeHandler());
    renderBar();
    expect(within(bar()).getByRole("link", { name: /^updates$/i })).toHaveAttribute("href", "/");
    expect(within(bar()).getByRole("button", { name: /^search$/i })).toBeInTheDocument();
    for (const svg of bar().querySelectorAll("svg")) {
      expect(svg).toHaveAttribute("aria-hidden", "true");
    }
  });
});

describe("BottomBar — the current page (NEU-3079, D-6)", () => {
  describe("signed out", () => {
    it.each(["/", "/feed"])("marks Updates on %s", (path) => {
      server.use(unauthMeHandler());
      renderBar(path);
      expect(current()).toEqual(["Updates"]);
    });

    it.each(["/calendar", "/calendar/at-home", "/calendar/my-films", "/calendar/my-films/at-home"])(
      "marks Calendar on %s",
      (path) => {
        server.use(unauthMeHandler());
        renderBar(path);
        expect(current()).toEqual(["Calendar"]);
      },
    );

    it("marks nothing on a film page", () => {
      server.use(unauthMeHandler());
      renderBar("/film/the-odyssey-2026");
      expect(current()).toEqual([]);
    });
  });

  it("marks Updates on /feed for an account with an unverified address too", async () => {
    server.use(meHandler({ email_verified: false }));
    renderBar("/feed");
    await screen.findByText(/signed in as/);
    expect(current()).toEqual(["Updates"]);
  });

  describe("with access", () => {
    it("marks only All updates on /feed", async () => {
      server.use(meHandler({ entitled: true }));
      renderBar("/feed");
      await screen.findByRole("link", { name: /^my feed$/i });
      expect(current()).toEqual(["All updates"]);
    });

    it("marks My feed on /", async () => {
      server.use(meHandler({ entitled: true }));
      renderBar("/");
      await screen.findByRole("link", { name: /^my feed$/i });
      expect(current()).toEqual(["My feed"]);
    });

    it("marks Calendar on /calendar", async () => {
      server.use(meHandler({ entitled: true }));
      renderBar("/calendar");
      await screen.findByRole("link", { name: /^my feed$/i });
      expect(current()).toEqual(["Calendar"]);
    });

    it("marks nothing on a film page", async () => {
      server.use(meHandler({ entitled: true }));
      renderBar("/film/the-odyssey-2026");
      await screen.findByRole("link", { name: /^my feed$/i });
      expect(current()).toEqual([]);
    });
  });
});
