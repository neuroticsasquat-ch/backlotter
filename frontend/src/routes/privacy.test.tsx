import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import PrivacyPage, { meta } from "@/routes/privacy";
import { sectionText } from "@/test/section-text";

describe("privacy route meta", () => {
  it("sets a Privacy-Policy title and a canonical link", () => {
    const tags = meta({
      location: { pathname: "/privacy" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags.some((t) => "title" in t && /Privacy Policy/.test(String(t.title)))).toBe(true);
    expect(tags.some((t) => "tagName" in t && t.tagName === "link" && t.rel === "canonical")).toBe(
      true,
    );
  });
});

describe("privacy route render", () => {
  it("renders the Privacy heading and the last-updated date", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    render(<Stub initialEntries={["/privacy"]} />);
    expect(
      await screen.findByRole("heading", { level: 1, name: /privacy policy/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/last updated: 2026-12-30/i)).toBeInTheDocument();
  });

  it("states we do not sell personal information and may sell aggregated data", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    render(<Stub initialEntries={["/privacy"]} />);
    await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
    expect(screen.getByText(/we do not sell, rent, lease, or trade/i)).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /aggregated and de-identified data/i }),
    ).toBeInTheDocument();
  });

  it("names the operator by trade name, not a personal name (NEU-1569)", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    const { container } = render(<Stub initialEntries={["/privacy"]} />);
    await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
    expect(container.textContent).toMatch(
      /neuroticsasquat\.ch, a trade name registered in Maryland/,
    );
    expect(container.textContent).not.toMatch(/Tom Boone/);
  });

  it("points an account holder to Settings for the export and deletion (AM-25, NEU-2605)", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    const { container } = render(<Stub initialEntries={["/privacy"]} />);
    await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
    expect(container.textContent).toContain(
      "If you have an account, you can download a copy of your data and delete your account at any time from your Settings page. If you joined the waitlist without an account, write to privacy@backlotter.com to confirm or remove your address. For any other request, contact us at privacy@backlotter.com. We will not discriminate against you for exercising these rights.",
    );
  });

  // WL-24, NEU-3405: each sentence lands verbatim, in the section its spec names.
  it.each([
    [
      "1. Information We Collect",
      "Waitlist — if you join the waitlist without an account, the email address you give us. We collect nothing else with it.",
    ],
    [
      "2. How We Use Your Information",
      "Tell you when subscriptions open, if you joined the waitlist;",
    ],
    [
      "3. Email Communications",
      "If you join the waitlist, we use your address to send you one email when subscriptions open, and for nothing else. That email includes a link that removes your address. Before then, you can ask us to remove it at privacy@backlotter.com, or leave the waitlist yourself if you joined while signed in to an account.",
    ],
    [
      "7. Data Retention and Deletion",
      "We keep a waitlist address until you remove it or until we have sent the email announcing that subscriptions are open, and we delete it within 30 days of sending that email.",
    ],
    [
      "10. Your Rights",
      "If you joined the waitlist without an account, write to privacy@backlotter.com to confirm or remove your address.",
    ],
    ["10. Your Rights", "(where required, e.g., the digest and the waitlist)"],
    // NEU-3405: subscriptions and Stripe.
    [
      "1. Information We Collect",
      "Subscription and payment — if you subscribe, you give your name, billing address and card details to Stripe, our payment processor, on Stripe's own pages. We do not receive or store your card number.",
    ],
    [
      "1. Information We Collect",
      "From Stripe, if you subscribe: your email address, the name you gave at checkout, the country of your billing address, and the state of your subscription. We keep your Stripe customer and subscription identifiers, your plan and its price, the subscription's status, the dates of your trial, paid period and renewal, whether it is set to end, when a payment failed, and which renewal we last sent you a notice about. We read the billing country to confirm the sale is in the United States and do not keep it or the rest of your billing address.",
    ],
    [
      "2. How We Use Your Information",
      "Take payment for a subscription and give your account the access it pays for;",
    ],
    [
      "2. How We Use Your Information",
      "Tell you before a subscription renews or its price changes;",
    ],
    [
      "3. Email Communications",
      "If you subscribe, we email you about the subscription: a link to set your password, a notice before each renewal, and notice of a price change. Stripe sends receipts and a reminder before a trial ends on our behalf. These are not marketing, and you receive them for as long as you have a subscription.",
    ],
    [
      "6. How We Share Personal Information",
      "(e.g., hosting, email delivery, payment processing, error monitoring)",
    ],
    [
      "6. How We Share Personal Information",
      "Stripe processes subscription payments. It receives what you enter at checkout and, from us, the plan you chose and, if you are signed in, your email address and an identifier for your account. Stripe uses this to take payment, calculate sales tax, prevent fraud and meet its own legal obligations, under its privacy policy.",
    ],
    [
      "7. Data Retention and Deletion",
      "When your account is deleted, we delete our record of your subscription and your customer record at Stripe. Stripe keeps records of the payments themselves for as long as tax and financial law requires.",
    ],
    [
      "8. Cookies",
      "Stripe's checkout and billing pages are on Stripe's own site and set their own cookies.",
    ],
  ])(
    "covers the waitlist and subscriptions in §%s (NEU-2629, NEU-3405)",
    async (section, sentence) => {
      const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
      render(<Stub initialEntries={["/privacy"]} />);
      await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
      expect(sectionText(section)).toContain(sentence);
    },
  );

  it("links Stripe's privacy policy (NEU-3405)", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    render(<Stub initialEntries={["/privacy"]} />);
    expect(await screen.findByRole("link", { name: "its privacy policy" })).toHaveAttribute(
      "href",
      "https://stripe.com/privacy",
    );
  });

  it("routes privacy requests to privacy@ (NEU-1569)", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    const { container } = render(<Stub initialEntries={["/privacy"]} />);
    await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
    expect(container.querySelector('a[href="mailto:privacy@backlotter.com"]')).not.toBeNull();
    expect(container.textContent).not.toMatch(/support@backlotter\.com/);
  });
});
