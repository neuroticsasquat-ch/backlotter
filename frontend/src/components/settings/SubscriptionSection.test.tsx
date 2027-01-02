import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse, http } from "msw";
import { useSignupPolicy } from "@/api/signup-policy";
import { useAuth } from "@/components/AuthContext";
import { env } from "@/env";
import { followGraphHandlers, makeFollow } from "@/test/msw/follows";
import { makeAuthedUser, makeSubscription } from "@/test/msw/me";
import { server } from "@/test/msw/server";
import { billingOnPolicy, signupPolicyHandler } from "@/test/msw/signup-policy";
import { renderSettingsSection } from "@/test/render-settings-section";
import { SubscriptionSection } from "./SubscriptionSection";

const PORTAL_URL = "https://billing.stripe.com/p/session/test_123";

afterEach(() => vi.unstubAllGlobals());

/** Says when the policy and the account have been read. The section shares both queries, so by
 *  then it has rendered with the answers, and a *Subscribe* that is absent is absent for good. */
function ReadStatus() {
  const policy = useSignupPolicy().status;
  const { user } = useAuth();
  return <p>{policy === "success" && user ? "Read" : "Reading"}</p>;
}

/** Render the section as `/me` describes the account, and wait for it and the signup policy. */
async function renderSection(
  account: Parameters<typeof makeAuthedUser>[0],
  policy = billingOnPolicy(),
  follows = 0,
) {
  server.use(
    policy,
    ...followGraphHandlers({
      limit: account?.entitled ? undefined : 5,
      follows: Array.from({ length: follows }, (_, i) => makeFollow({ entity_id: `${i + 1}` })),
    }).handlers,
  );
  renderSettingsSection(
    <>
      <ReadStatus />
      <SubscriptionSection user={makeAuthedUser(account)} />
    </>,
    { me: account },
  );
  await screen.findByText("Read");
}

const section = () =>
  screen.getByRole("heading", { level: 3, name: "Subscription" }).closest("section")!;

/** What the section offers, by name, in order. */
const actions = () =>
  [...screen.queryAllByRole("button"), ...screen.queryAllByRole("link")].map(
    (control) => control.textContent,
  );

/** The portal route, and the CSRF header of each call to it. */
function portalHandler(answer: () => Response = () => HttpResponse.json({ url: PORTAL_URL })) {
  const csrf: (string | null)[] = [];
  server.use(
    http.post(`${env.apiBaseUrl}/me/billing/portal`, ({ request }) => {
      csrf.push(request.headers.get("X-CSRF-Token"));
      return answer();
    }),
  );
  return csrf;
}

describe("SubscriptionSection", () => {
  describe("with a subscription", () => {
    it.each([
      ["monthly", "Monthly plan", "Trial ends Jan 11, 2027, then $4 a month"],
      ["annual", "Annual plan", "Trial ends Jan 11, 2027, then $40 a year"],
    ] as const)(
      "says when a %s trial ends and what it then costs",
      async (plan, name, sentence) => {
        await renderSection({
          entitled: true,
          subscription: makeSubscription({ plan }),
        });
        expect(section()).toHaveTextContent(name);
        expect(section()).toHaveTextContent(sentence);
        expect(actions()).toEqual(["Manage subscription"]);
      },
    );

    it("says when an active one renews", async () => {
      await renderSection({
        entitled: true,
        subscription: makeSubscription({
          status: "active",
          plan: "annual",
          current_period_end: "2028-01-11T12:00:00Z",
        }),
      });
      expect(section()).toHaveTextContent("Annual plan");
      expect(section()).toHaveTextContent("Renews Jan 11, 2028");
      expect(actions()).toEqual(["Manage subscription"]);
    });

    it.each(["active", "trialing"])(
      "says when a cancelled one that is %s ends, and promises no charge",
      async (status) => {
        await renderSection({
          entitled: true,
          subscription: makeSubscription({ status, cancel_at_period_end: true }),
        });
        expect(section()).toHaveTextContent("Monthly plan");
        expect(section()).toHaveTextContent("Ends Jan 11, 2027");
        expect(section()).not.toHaveTextContent(/renews|then \$/i);
        expect(actions()).toEqual(["Manage subscription"]);
      },
    );

    it("says a payment failed and until when it is retried", async () => {
      await renderSection({
        entitled: true,
        subscription: makeSubscription({
          status: "past_due",
          grace_until: "2027-01-18T12:00:00Z",
        }),
      });
      expect(section()).toHaveTextContent("Monthly plan");
      expect(section()).toHaveTextContent("Payment failed. We're retrying until Jan 18, 2027.");
      expect(actions()).toEqual(["Manage subscription"]);
    });

    it("offers Manage subscription and Subscribe to a free account whose subscription ended", async () => {
      await renderSection({
        entitled: false,
        subscription: makeSubscription({ status: "canceled" }),
      });
      expect(actions()).toEqual(["Manage subscription", "Subscribe"]);
      expect(section()).toHaveTextContent("Your subscription has ended.");
      expect(section()).not.toHaveTextContent(/monthly plan|access until/i);
    });

    it("gives the comp's date once the subscription beside it has ended", async () => {
      await renderSection({
        entitled: true,
        entitled_until: "2027-03-01T23:59:59Z",
        subscription: makeSubscription({ status: "canceled" }),
      });
      expect(actions()).toEqual(["Manage subscription", "Subscribe"]);
      expect(section()).toHaveTextContent("Your subscription has ended.");
      expect(section()).toHaveTextContent("Access until Mar 1, 2027");
    });

    it("offers no second one while Stripe has stopped collecting for it", async () => {
      // Checkout would answer `409 already_subscribed`.
      await renderSection({
        entitled: false,
        subscription: makeSubscription({ status: "unpaid" }),
      });
      expect(section()).toHaveTextContent("Your subscription is not active.");
      expect(actions()).toEqual(["Manage subscription"]);
    });
  });

  describe("without a subscription", () => {
    it("gives a comp's end date, as the day the admin picked, and offers Subscribe", async () => {
      await renderSection({
        entitled: true,
        entitled_until: "2027-03-01T23:59:59Z",
      });
      expect(section()).toHaveTextContent("Access until Mar 1, 2027");
      expect(actions()).toEqual(["Subscribe"]);
      expect(screen.getByRole("link", { name: "Subscribe" })).toHaveAttribute("href", "/subscribe");
    });

    it("offers a free account Subscribe, and does not show when its access ended", async () => {
      await renderSection({
        entitled: false,
        entitled_until: "2026-03-01T23:59:59Z",
      });
      expect(section()).not.toHaveTextContent(/access until|2026/i);
      expect(actions()).toEqual(["Subscribe"]);
    });
  });

  describe("while billing is off (SB-16)", () => {
    const billingOff = () => signupPolicyHandler({ billing_enabled: false });

    it.each([
      ["an entitled account", { entitled: true }],
      ["an unverified account", { entitled: false, email_verified: false }],
    ])("renders nothing for %s with no subscription", async (_who, account) => {
      await renderSection(account, billingOff());
      expect(screen.queryByRole("heading")).not.toBeInTheDocument();
      expect(actions()).toEqual([]);
    });

    it("still shows a subscription there is, and offers a free account the waitlist", async () => {
      await renderSection({ subscription: makeSubscription({ status: "canceled" }) }, billingOff());
      expect(screen.getByText("Your subscription has ended.")).toBeInTheDocument();
      await screen.findByRole("button", { name: "Tell me when subscriptions open" });
      expect(actions()).toEqual(["Manage subscription", "Tell me when subscriptions open"]);
    });
  });

  describe("for a free account (FT-25)", () => {
    it("counts its follows against the limit, above Subscribe", async () => {
      await renderSection({ entitled: false }, billingOnPolicy(), 3);

      const line = await screen.findByText("Free account: 3 of 5 follows.");
      const subscribe = screen.getByRole("link", { name: "Subscribe" });
      expect(line.compareDocumentPosition(subscribe)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    });

    it("offers the waitlist in place of Subscribe while billing is off", async () => {
      await renderSection({ entitled: false }, signupPolicyHandler({ billing_enabled: false }), 3);

      expect(await screen.findByText("Free account: 3 of 5 follows.")).toBeInTheDocument();
      await screen.findByRole("button", { name: "Tell me when subscriptions open" });
      expect(actions()).toEqual(["Tell me when subscriptions open"]);
    });

    it("counts dormant follows too, beside the subscription that ended", async () => {
      await renderSection(
        { entitled: false, subscription: makeSubscription({ status: "canceled" }) },
        billingOnPolicy(),
        7,
      );

      expect(await screen.findByText("Free account: 7 of 5 follows.")).toBeInTheDocument();
      expect(section()).toHaveTextContent("Your subscription has ended.");
    });

    it("counts again on the next visit, for a follow made elsewhere on the site", async () => {
      const graph = followGraphHandlers({ limit: 5, follows: [makeFollow()] });
      server.use(...graph.handlers);
      function Visits() {
        const [here, setHere] = useState(true);
        return (
          <>
            <button onClick={() => setHere((was) => !was)}>Leave or return</button>
            {here && <SubscriptionSection user={makeAuthedUser({ entitled: false })} />}
          </>
        );
      }
      renderSettingsSection(<Visits />, { me: { entitled: false } });
      expect(await screen.findByText("Free account: 1 of 5 follows.")).toBeInTheDocument();

      const move = screen.getByRole("button", { name: "Leave or return" });
      await userEvent.click(move);
      graph.follows.push(makeFollow({ entity_id: "2" }));
      await userEvent.click(move);

      expect(await screen.findByText("Free account: 2 of 5 follows.")).toBeInTheDocument();
    });

    it("says nothing of the kind to an entitled account", async () => {
      await renderSection({ entitled: true, subscription: makeSubscription() });
      expect(section()).not.toHaveTextContent(/free account/i);
    });
  });

  describe("Manage subscription", () => {
    const subscribed = { entitled: true, subscription: makeSubscription() };

    it("posts with the CSRF header and goes to the URL it is answered", async () => {
      const assign = vi.fn();
      vi.stubGlobal("location", { ...window.location, assign });
      const csrf = portalHandler();
      await renderSection(subscribed);

      await userEvent.click(screen.getByRole("button", { name: "Manage subscription" }));

      await waitFor(() => expect(assign).toHaveBeenCalledWith(PORTAL_URL));
      expect(csrf).toEqual(["test-csrf"]);
    });

    it("says so when Stripe does not answer, and can be tried again", async () => {
      portalHandler(() => HttpResponse.json({ detail: "stripe_unavailable" }, { status: 503 }));
      await renderSection(subscribed);

      await userEvent.click(screen.getByRole("button", { name: "Manage subscription" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(
        "We couldn't open the page that manages your subscription. Try again in a moment.",
      );
      expect(screen.getByRole("button", { name: "Manage subscription" })).toBeEnabled();
    });
  });
});
