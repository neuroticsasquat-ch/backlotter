import { afterEach, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { HttpResponse, http } from "msw";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import { AuthProvider } from "@/components/AuthContext";
import { signupPolicyKey } from "@/api/signup-policy";
import { billingOnPolicy, signupPolicyFails, signupPolicyHandler } from "@/test/msw/signup-policy";
import { AccountArea, accountQueryClient } from "./HeaderAccount";
import HeaderAccount from "./HeaderAccount";

let qc: QueryClient;
function renderAccountArea() {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <MemoryRouter>
          <AccountArea />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("HeaderAccount", () => {
  // The default export uses the module-level `accountQueryClient` singleton, which
  // persists across tests in this file. Reset it between cases so the singleton-dependent
  // tests below are order-independent.
  afterEach(() => accountQueryClient.clear());

  /** Reversed by NEU-1407. This used to render nothing at all when logged out, which left
   *  the site with no way into itself — the admin had to type `/login`. Sign up stays absent
   *  until there is a subscription to sell (NEU-1409). */
  it("offers Log in when unauthenticated", async () => {
    server.use(unauthMeHandler());
    renderAccountArea();

    const login = await screen.findByRole("link", { name: /log in/i });
    expect(login.getAttribute("href")).toContain("/login?next=");
    expect(screen.queryByRole("link", { name: /sign up/i })).not.toBeInTheDocument();
  });

  describe("the hamburger's waitlist row (WL-19)", () => {
    /** Wait until the policy read has answered, so an absent row is the answer's doing and
     *  not the loading state's. */
    const policySettled = (status: "success" | "error") =>
      waitFor(() => expect(qc.getQueryState(signupPolicyKey)?.status).toBe(status));

    it("offers Join the waitlist under Log in while the waitlist is open", async () => {
      server.use(
        unauthMeHandler(),
        signupPolicyHandler({ invite_required: true, waitlist_open: true }),
      );
      renderAccountArea();

      const waitlist = await screen.findByRole("link", { name: /join the waitlist/i });
      expect(waitlist).toHaveAttribute("href", "/waitlist");
      expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
        "Log in",
        "Join the waitlist",
      ]);
    });

    it("leaves it out while the waitlist is closed", async () => {
      server.use(
        unauthMeHandler(),
        signupPolicyHandler({ invite_required: true, waitlist_open: false }),
      );
      renderAccountArea();

      await screen.findByRole("link", { name: /log in/i });
      await policySettled("success");
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
    });

    it("leaves it out when the policy read fails", async () => {
      server.use(unauthMeHandler(), signupPolicyFails());
      renderAccountArea();

      await screen.findByRole("link", { name: /log in/i });
      await policySettled("error");
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
    });

    it("is never offered to a signed-in account, even with the waitlist open", async () => {
      server.use(
        meHandler({ entitled: false }),
        signupPolicyHandler({ invite_required: true, waitlist_open: true }),
      );
      renderAccountArea();

      await screen.findByRole("button", { name: /log out/i });
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
    });
  });

  describe("the hamburger's Subscribe row (SB-15)", () => {
    const policyRead = () =>
      waitFor(() => expect(qc.getQueryState(signupPolicyKey)?.status).toBe("success"));

    it("takes the waitlist row's place for an anonymous visitor", async () => {
      server.use(unauthMeHandler(), billingOnPolicy());
      renderAccountArea();

      expect(await screen.findByRole("link", { name: "Subscribe" })).toHaveAttribute(
        "href",
        "/subscribe",
      );
      expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
        "Log in",
        "Subscribe",
      ]);
    });

    it("is offered to a free account, after Follows (FT-25)", async () => {
      server.use(meHandler({ entitled: false }), billingOnPolicy());
      renderAccountArea();

      expect(await screen.findByRole("link", { name: "Subscribe" })).toHaveAttribute(
        "href",
        "/subscribe",
      );
    });

    it("is not offered to a free account while billing is off", async () => {
      server.use(meHandler({ entitled: false }), signupPolicyHandler());
      renderAccountArea();

      await screen.findByRole("button", { name: /log out/i });
      await policyRead();
      expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
    });

    it("is not offered to an entitled account", async () => {
      server.use(meHandler({ entitled: true }), billingOnPolicy());
      renderAccountArea();

      await screen.findByRole("button", { name: /log out/i });
      // The anonymous rows, up until the account resolved, are what asked.
      await policyRead();
      expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
    });
  });

  it("shows account menu when signed in as a non-admin", async () => {
    server.use(meHandler({ is_admin: false }));
    renderAccountArea();
    await screen.findByRole("button", { name: /log out/i });
    expect(screen.getByText("Test User")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /admin/i })).not.toBeInTheDocument();
  });

  it("shows Admin link when signed in as admin", async () => {
    server.use(meHandler({ is_admin: true }));
    renderAccountArea();
    const adminLink = await screen.findByRole("link", { name: /admin/i });
    expect(adminLink).toHaveAttribute("href", "/admin/ingest");
  });

  it.each([
    ["a free account", false],
    ["an entitled account", true],
  ])("shows the Follows link to %s, and no Watchlist beside it (EF-14)", async (_, entitled) => {
    server.use(meHandler({ entitled }));
    renderAccountArea();

    expect(await screen.findByRole("link", { name: "Follows" })).toHaveAttribute(
      "href",
      "/me/follows",
    );
    expect(screen.queryByRole("link", { name: "Watchlist" })).not.toBeInTheDocument();
    // IO-13: no "Redo onboarding" beside it, and nothing else leading to `/welcome`.
    expect(screen.getAllByRole("link").map((link) => link.getAttribute("href"))).not.toContain(
      "/welcome",
    );
  });

  it("leaves it out for an account that cannot follow until it confirms its address", async () => {
    server.use(meHandler({ email_verified: false }));
    renderAccountArea();

    // Keyed off a post-auth control, so this is not passing merely because auth has not
    // resolved: the account is signed in and the link is still absent.
    await screen.findByRole("button", { name: /log out/i });
    expect(screen.queryByRole("link", { name: "Follows" })).not.toBeInTheDocument();
  });

  it("shows the Settings link to every signed-in account, grant or not", async () => {
    server.use(meHandler({ entitled: false }));
    renderAccountArea();

    expect(await screen.findByRole("link", { name: "Settings" })).toHaveAttribute(
      "href",
      "/me/settings",
    );
  });

  it("clears the account UI after logout", async () => {
    server.use(
      meHandler({ is_admin: false }),
      http.post(`${env.apiBaseUrl}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    );
    renderAccountArea();
    const logoutButton = await screen.findByRole("button", { name: /log out/i });
    await userEvent.click(logoutButton);
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /log out/i })).not.toBeInTheDocument(),
    );
  });

  it("island smoke test: default export renders the logged-out offer without explicit providers", async () => {
    server.use(unauthMeHandler());
    render(
      <MemoryRouter>
        <HeaderAccount />
      </MemoryRouter>,
    );
    expect(await screen.findByRole("link", { name: /log in/i })).toBeInTheDocument();
  });

  it("refetches /me on mount, overriding a stale cached logout state", async () => {
    // Simulate the singleton holding a still-fresh me=null (e.g. from an earlier public
    // visit) after the admin logs in via the SPA shell.
    accountQueryClient.setQueryData(["me"], null);
    server.use(meHandler({ is_admin: false }));
    render(
      <MemoryRouter>
        <HeaderAccount />
      </MemoryRouter>,
    );
    // refetchOnMount:"always" forces a fresh /me despite the cached null, so the header
    // reflects the authed session instead of staying empty.
    expect(await screen.findByRole("button", { name: /log out/i })).toBeInTheDocument();
  });
});
