import { describe, expect, it } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { createRoutesStub, useLocation, useNavigationType } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { env } from "@/env";
import { server } from "@/test/msw/server";
import { makeSubscription, meHandler } from "@/test/msw/me";
import { UA_SAFARI_IPHONE, makeSession } from "@/test/msw/sessions";
import { settingsHandlers } from "@/test/msw/settings";
import { billingOnPolicy } from "@/test/msw/signup-policy";
import { myWaitlistHandlers } from "@/test/msw/waitlist";
import { Settings } from "./Settings";

/** Where the router thinks it is, and how it got there — so a test can tell a `replace` from a
 *  `push`, which the memory router otherwise gives no way to see. */
function LocationProbe() {
  const location = useLocation();
  const navigationType = useNavigationType();
  return <output data-testid="location">{`${location.search}|${navigationType}`}</output>;
}

function renderPage(
  me: Parameters<typeof meHandler>[0] = { entitled: true },
  settings = settingsHandlers(),
  path = "/me/settings",
) {
  server.use(meHandler(me), ...settings.handlers);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Stub = createRoutesStub([
    {
      path: "/me/settings",
      Component: () => (
        <>
          <Settings />
          <LocationProbe />
        </>
      ),
    },
    { path: "/me/follows", Component: () => <p>Follows page</p> },
    { path: "/feed", Component: () => <p>Global feed</p> },
  ]);
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <Stub initialEntries={[path]} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return settings;
}

/** The page as a reader scans it: each group's `h2`, and the `h3` of every section in it. */
function outline() {
  return screen.getAllByRole("heading", { level: 2 }).map((group) => {
    const region = group.closest("section");
    if (!region) throw new Error(`group heading "${group.textContent}" is outside its section`);
    return {
      group: group.textContent,
      sections: within(region)
        .getAllByRole("heading", { level: 3 })
        .map((heading) => heading.textContent),
    };
  });
}

describe("Settings", () => {
  describe("groups (AM-1)", () => {
    it("puts each section under Account, Security, Delivery or Your data for an entitled account", async () => {
      renderPage({ entitled: true });

      await screen.findByRole("heading", { name: /digest/i });
      expect(outline()).toEqual([
        { group: "Account", sections: ["Account", "Display name", "Change your email"] },
        { group: "Security", sections: ["Change your password", "Sessions"] },
        { group: "Delivery", sections: ["Digest email", "Calendar", "Your follows"] },
        { group: "Your data", sections: ["Download your data", "Delete account"] },
      ]);
    });

    it("holds only the locked panel in Delivery for an account without a grant, and still offers the export and deletion", async () => {
      renderPage({ entitled: false });

      await screen.findByRole("heading", { name: /not open yet/i });
      expect(outline()).toEqual([
        { group: "Account", sections: ["Account", "Display name", "Change your email"] },
        { group: "Security", sections: ["Change your password", "Sessions"] },
        { group: "Delivery", sections: ["Delivery is not open yet"] },
        { group: "Your data", sections: ["Download your data", "Delete account"] },
      ]);
    });
  });

  describe("the subscription (AM-2, SB-14)", () => {
    it("sits between Account and Security, for an account without access too", async () => {
      renderPage({ entitled: false, subscription: makeSubscription({ status: "canceled" }) });

      await screen.findByRole("button", { name: "Manage subscription" });
      expect(outline().map(({ group }) => group)).toEqual([
        "Account",
        "Subscription",
        "Security",
        "Delivery",
        "Your data",
      ]);
    });
  });

  describe("unsubscribe landing (DC-10)", () => {
    it("says the digest is off above the cadence control, and drops the parameter by replace", async () => {
      renderPage(
        { entitled: true },
        settingsHandlers({ digest_cadence: "off" }),
        "/me/settings?digest=off",
      );

      const notice = await screen.findByText("Your digest is off.");
      const off = screen.getByRole("radio", { name: /off/i });
      expect(off).toBeChecked();
      expect(notice.compareDocumentPosition(off) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      // Gone from the URL, so a reload does not show the notice again — and replaced rather
      // than pushed, so Back does not walk into it either.
      await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(/^\|REPLACE$/));
      expect(screen.getByText("Your digest is off.")).toBeInTheDocument();
    });

    it("shows nothing on an ordinary visit, whatever the cadence", async () => {
      renderPage({ entitled: true }, settingsHandlers({ digest_cadence: "off" }));

      expect(await screen.findByRole("radio", { name: /off/i })).toBeChecked();
      expect(screen.queryByText("Your digest is off.")).not.toBeInTheDocument();
    });

    it("takes the notice down for good once another cadence is chosen", async () => {
      renderPage(
        { entitled: true },
        settingsHandlers({ digest_cadence: "off" }),
        "/me/settings?digest=off",
      );

      expect(await screen.findByText("Your digest is off.")).toBeInTheDocument();
      await userEvent.click(screen.getByRole("radio", { name: /weekly/i }));

      await waitFor(() =>
        expect(screen.queryByText("Your digest is off.")).not.toBeInTheDocument(),
      );

      // Back to Off is a choice made on this page, not the unsubscribe it confirmed: the saved
      // cadence is true, the notice is not shown twice.
      await userEvent.click(screen.getByRole("radio", { name: /off/i }));
      await waitFor(() => expect(screen.getByRole("radio", { name: /off/i })).toBeChecked());
      expect(screen.queryByText("Your digest is off.")).not.toBeInTheDocument();
    });

    it("drops the parameter for an account without a grant too", async () => {
      renderPage({ entitled: false }, settingsHandlers(), "/me/settings?digest=off");

      expect(await screen.findByRole("heading", { name: /not open yet/i })).toBeInTheDocument();
      await waitFor(() => expect(screen.getByTestId("location")).toHaveTextContent(/^\|REPLACE$/));
    });
  });

  describe("access (D-41)", () => {
    it("renders the delivery block and the subscriber links for an entitled account", async () => {
      renderPage({ entitled: true });

      expect(await screen.findByRole("heading", { name: /digest/i })).toBeInTheDocument();
      // "Your follows" holds two links and nothing else (IO-13): the follows list, and the page
      // that imports a watchlist into it.
      const follows = screen.getByRole("region", { name: "Your follows" });
      expect(
        within(follows)
          .getAllByRole("link")
          .map((link) => [link.textContent, link.getAttribute("href")]),
      ).toEqual([
        ["Follows", "/me/follows"],
        ["Import a watchlist", "/me/import"],
      ]);
      // No Watchlist page row (EF-14), no way back into `/welcome`, and no TMDB connect
      // control: that lives on the import page, the one that finishes its return (IO-4).
      expect(screen.queryByRole("link", { name: /^watchlist$/i })).toBeNull();
      expect(screen.queryByRole("link", { name: /onboarding/i })).toBeNull();
      expect(screen.queryByRole("link", { name: /connect tmdb/i })).toBeNull();
      // The calendar feed is its own ticket's section (NEU-1384).
      expect(screen.getByRole("heading", { name: /calendar/i })).toBeInTheDocument();
    });

    it("has no Alerts or browser-notification section, only the digest (ADR-0021)", async () => {
      renderPage({ entitled: true });

      await screen.findByRole("heading", { name: /digest/i });
      expect(
        screen.getAllByRole("heading", { level: 3 }).map((heading) => heading.textContent),
      ).toEqual([
        "Account",
        "Display name",
        "Change your email",
        "Change your password",
        "Sessions",
        "Digest email",
        "Calendar",
        "Your follows",
        "Download your data",
        "Delete account",
      ]);
    });

    it("shows the account basics and a locked panel instead of the delivery block without a grant", async () => {
      const seen: string[] = [];
      server.use(
        http.get(`${env.apiBaseUrl}/me/settings`, () => {
          seen.push("settings");
          return HttpResponse.json({ detail: "entitlement_required" }, { status: 403 });
        }),
      );
      renderPage({ entitled: false, email: "locked@example.com" });

      // Keyed off the locked panel, which only renders once the account has resolved.
      expect(await screen.findByRole("heading", { name: /not open yet/i })).toBeInTheDocument();
      expect(screen.getByText("locked@example.com")).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: /change your password/i })).toBeInTheDocument();
      expect(screen.queryByRole("radio")).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /connect tmdb/i })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /redo onboarding/i })).not.toBeInTheDocument();
      // Nothing was asked of a route that would only have answered 403.
      expect(seen).toEqual([]);
    });
  });

  describe("Subscribe in the locked delivery section (SB-15)", () => {
    it("takes the place of the waitlist and the sentence when billing is on", async () => {
      server.use(billingOnPolicy());
      renderPage({ entitled: false });

      const section = (
        await screen.findByRole("heading", { name: "Delivery needs a subscription" })
      ).closest("section")!;
      expect(within(section).getByRole("link", { name: "Subscribe" })).toHaveAttribute(
        "href",
        "/subscribe",
      );
      expect(within(section).queryByText(/nothing to buy|build that tier/i)).toBeNull();
      expect(
        within(section).queryByRole("button", { name: "Tell me when subscriptions open" }),
      ).toBeNull();
    });

    it("is not offered to an entitled account", async () => {
      server.use(billingOnPolicy());
      renderPage({ entitled: true });

      const delivery = (await screen.findByRole("heading", { name: "Delivery" })).closest(
        "section",
      )!;
      await within(delivery).findByRole("heading", { name: /digest/i });
      // By address, because the Calendar section has a "Subscribe" of its own, to the iCal feed.
      const hrefs = within(delivery)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href"));
      expect(hrefs).not.toContain("/subscribe");
    });
  });

  describe("waitlist control (WL-19)", () => {
    it("offers a locked account the waitlist in the locked delivery section", async () => {
      renderPage({ entitled: false });

      const section = (await screen.findByRole("heading", { name: /not open yet/i })).closest(
        "section",
      )!;
      expect(
        await within(section).findByRole("button", { name: "Tell me when subscriptions open" }),
      ).toBeInTheDocument();
    });

    it("never offers it to an entitled account, nor asks for the membership", async () => {
      const waitlist = myWaitlistHandlers();
      server.use(...waitlist.handlers);
      renderPage({ entitled: true });

      await screen.findByRole("heading", { name: /digest/i });
      expect(
        screen.queryByRole("button", { name: "Tell me when subscriptions open" }),
      ).not.toBeInTheDocument();
      expect(waitlist.calls.get).toBe(0);
    });
  });

  describe("across sections", () => {
    it("sends the CSRF token a password change rotated with the next mutation from another section", async () => {
      const csrf: (string | null)[] = [];
      renderPage();
      // Registered after the page's own handlers so these take precedence over them.
      server.use(
        http.post(`${env.apiBaseUrl}/auth/password`, () =>
          HttpResponse.json({
            id: "u1",
            email: "a@b.com",
            display_name: "Test User",
            is_admin: false,
            email_verified: true,
            entitled: true,
            created_at: new Date().toISOString(),
            csrf_token: "rotated-csrf",
          }),
        ),
        http.patch(`${env.apiBaseUrl}/me/settings`, ({ request }) => {
          csrf.push(request.headers.get("X-CSRF-Token"));
          return HttpResponse.json({
            digest_cadence: "daily",
            ical_token: "t",
            created_at: "",
            updated_at: "",
          });
        }),
      );

      const form = await screen.findByRole("form", { name: /change your password/i });
      await userEvent.type(within(form).getByLabelText(/current password/i), "hunter2hunter2");
      await userEvent.type(within(form).getByLabelText(/new password/i), "correct-horse-battery");
      await userEvent.click(within(form).getByRole("button", { name: /change password/i }));
      expect(await screen.findByText(/password changed/i)).toBeInTheDocument();

      // The digest is a different section, in a different file: the token has to reach it
      // through the shared client, not through anything the password form hands it.
      await userEvent.click(await screen.findByRole("radio", { name: /daily/i }));
      await waitFor(() => expect(csrf).toEqual(["rotated-csrf"]));
    });

    it("re-reads the session list after a password change, which replaced every session", async () => {
      let sessions = [
        makeSession({ id: "s-old" }),
        makeSession({ id: "s-phone", current: false, user_agent: UA_SAFARI_IPHONE }),
      ];
      renderPage();
      server.use(
        http.get(`${env.apiBaseUrl}/me/sessions`, () => HttpResponse.json({ items: sessions })),
        http.post(`${env.apiBaseUrl}/auth/password`, () => {
          // As the backend does: every session the account had is gone, and this one is new.
          sessions = [makeSession({ id: "s-new" })];
          return HttpResponse.json({
            id: "u1",
            email: "a@b.com",
            display_name: "Test User",
            is_admin: false,
            email_verified: true,
            entitled: true,
            created_at: new Date().toISOString(),
            csrf_token: "rotated-csrf",
          });
        }),
      );
      expect(await screen.findByText("Safari on iOS")).toBeInTheDocument();

      const form = await screen.findByRole("form", { name: /change your password/i });
      await userEvent.type(within(form).getByLabelText(/current password/i), "hunter2hunter2");
      await userEvent.type(within(form).getByLabelText(/new password/i), "correct-horse-battery");
      await userEvent.click(within(form).getByRole("button", { name: /change password/i }));

      await waitFor(() => expect(screen.queryByText("Safari on iOS")).not.toBeInTheDocument());
      expect(screen.getByText("This device")).toBeInTheDocument();
    });
  });
});
