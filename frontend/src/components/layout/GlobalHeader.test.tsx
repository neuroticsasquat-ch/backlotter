import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { WORDMARK } from "@/components/layout/nav-items";
import { server } from "@/test/msw/server";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import { GlobalHeader } from "@/components/layout/GlobalHeader";

/** The providers `PublicLayout` supplies in the app. `PrimaryNav` needs them now that the
 *  nav depends on whether the reader has a timeline (NEU-1407). */
function renderHeader(path = "/") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <GlobalHeader />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const primaryNav = () => screen.getByRole("navigation", { name: /primary navigation/i });

describe("GlobalHeader", () => {
  it("renders the wordmark linking to the feed root", () => {
    server.use(unauthMeHandler());
    renderHeader();
    const banner = screen.getByRole("banner");
    const wordmark = within(banner).getByRole("link", { name: new RegExp(WORDMARK, "i") });
    expect(wordmark).toHaveAttribute("href", "/");
  });

  it("names the wordmark link with its visible words, in order", () => {
    // Lighthouse's label-content-name-mismatch: voice control reaches a link by the
    // words it shows, so the accessible name must contain exactly those words. axe joins
    // adjacent spans with no space, so the text itself needs one between the wordmark and
    // the tagline, or it reads "backlotterproduction log" whatever the label says.
    server.use(unauthMeHandler());
    renderHeader();
    const wordmark = within(screen.getByRole("banner")).getByRole("link", {
      name: /backlotter/i,
    });
    expect(wordmark).toHaveAccessibleName("backlotter production log");
    expect(wordmark.textContent).toBe("backlotter production log");
  });

  it("does not render the search box (it lives in its own bar below the header)", () => {
    server.use(unauthMeHandler());
    renderHeader();
    expect(screen.queryByRole("search")).toBeNull();
  });

  describe("the primary nav", () => {
    /**
     * `/` renders the global feed for a reader with no timeline, which is exactly what
     * `/feed` renders — two names for one destination. Only one survives.
     */
    it("names one updates destination for an anonymous visitor", () => {
      server.use(unauthMeHandler());
      renderHeader();

      const nav = primaryNav();
      expect(within(nav).getByRole("link", { name: /^updates$/i })).toHaveAttribute("href", "/");
      expect(within(nav).getByRole("link", { name: /^calendar$/i })).toHaveAttribute(
        "href",
        "/calendar",
      );
      expect(within(nav).queryByRole("link", { name: /^all updates$/i })).toBeNull();
      expect(within(nav).queryByRole("link", { name: /^my feed$/i })).toBeNull();
      expect(within(nav).queryByRole("link", { name: /^browse$/i })).toBeNull();
      expect(within(nav).queryByRole("link", { name: /^search$/i })).toBeNull();
    });

    it("names both, and says which is which, for an entitled account", async () => {
      server.use(meHandler({ entitled: true }));
      renderHeader();

      const myFeed = await within(primaryNav()).findByRole("link", { name: /^my feed$/i });
      expect(myFeed).toHaveAttribute("href", "/");
      expect(within(primaryNav()).getByRole("link", { name: /^all updates$/i })).toHaveAttribute(
        "href",
        "/feed",
      );
      // `/calendar` is All releases for everyone; the reader's own films have their own address.
      expect(within(primaryNav()).getByRole("link", { name: /^calendar$/i })).toHaveAttribute(
        "href",
        "/calendar/my-films",
      );
    });

    // The item links to one calendar address and is the current page on all four (NEU-1544).
    it.each(["/calendar", "/calendar/at-home", "/calendar/my-films", "/calendar/my-films/at-home"])(
      "marks Calendar current for an entitled account at %s",
      async (path) => {
        server.use(meHandler({ entitled: true }));
        renderHeader(path);

        await within(primaryNav()).findByRole("link", { name: /^my feed$/i });
        const calendar = within(primaryNav()).getByRole("link", { name: /^calendar$/i });
        expect(calendar).toHaveAttribute("aria-current", "page");
        expect(within(primaryNav()).getByRole("link", { name: /^my feed$/i })).not.toHaveAttribute(
          "aria-current",
        );
      },
    );

    it("names both for a free account", async () => {
      server.use(meHandler({ entitled: false }));
      renderHeader();

      expect(await within(primaryNav()).findByRole("link", { name: /^my feed$/i })).toHaveAttribute(
        "href",
        "/",
      );
      expect(within(primaryNav()).getByRole("link", { name: /^all updates$/i })).toHaveAttribute(
        "href",
        "/feed",
      );
    });

    it("collapses them for a signed-in account with an unverified address", async () => {
      server.use(meHandler({ email_verified: false }));
      renderHeader();

      // Keyed off the named account menu, which only appears once `/me` has resolved — so this
      // is the unverified state and not merely the pre-auth render.
      await screen.findByRole("button", { name: /test user — account menu/i });
      expect(within(primaryNav()).getByRole("link", { name: /^updates$/i })).toBeInTheDocument();
      expect(within(primaryNav()).queryByRole("link", { name: /^all updates$/i })).toBeNull();
    });
  });

  it("gives an anonymous visitor an account menu with a way in", async () => {
    server.use(unauthMeHandler());
    renderHeader();

    expect(await screen.findByRole("button", { name: /^account menu$/i })).toBeInTheDocument();
  });
});
