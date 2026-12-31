import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import TermsPage, { meta } from "@/routes/terms";
import { sectionElements, sectionText } from "@/test/section-text";

describe("terms route meta", () => {
  it("sets a Terms-of-Service title and a canonical link", () => {
    const tags = meta({
      location: { pathname: "/terms" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags.some((t) => "title" in t && /Terms of Service/.test(String(t.title)))).toBe(true);
    expect(tags.some((t) => "tagName" in t && t.tagName === "link" && t.rel === "canonical")).toBe(
      true,
    );
  });
});

describe("terms route render", () => {
  it("renders the Terms heading and the last-updated date", async () => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    render(<Stub initialEntries={["/terms"]} />);
    expect(
      await screen.findByRole("heading", { level: 1, name: /terms of service/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/last updated: 2026-12-31/i)).toBeInTheDocument();
  });

  it("links to the privacy policy", async () => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    const { container } = render(<Stub initialEntries={["/terms"]} />);
    await screen.findByRole("heading", { level: 1, name: /terms of service/i });
    expect(container.querySelector('a[href="/privacy"]')).not.toBeNull();
  });

  it("names the operator by trade name and links support@ (NEU-1569)", async () => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    const { container } = render(<Stub initialEntries={["/terms"]} />);
    await screen.findByRole("heading", { level: 1, name: /terms of service/i });
    expect(container.textContent).toMatch(
      /neuroticsasquat\.ch, a trade name registered in Maryland/,
    );
    expect(container.textContent).not.toMatch(/Tom Boone/);
    expect(container.querySelector('a[href="mailto:support@backlotter.com"]')).not.toBeNull();
  });

  // NEU-3405: the approved wording lands verbatim, in the section the spec names.
  it.each([
    [
      "Some features of the Service need a paid subscription",
      "Some features of the Service need a paid subscription.",
    ],
    [
      "Plans and price",
      "Plans and price. A subscription is on one of two plans: $4 a month or $40 a year. Prices are in US dollars and do not include sales tax, which is added at checkout where it applies.",
    ],
    [
      "United States only",
      "United States only. Subscriptions are sold only to buyers with a billing address in the United States. If you give a billing address elsewhere, we cancel the subscription and refund anything it charged.",
    ],
    [
      "Free trial",
      "Free trial. Your first subscription starts with a 14-day free trial. We take your card details when you subscribe and charge the plan's price when the trial ends, unless you cancel before then. The date of that first charge is shown before you pay. Each account gets one trial: if you have subscribed before, you are charged when you subscribe. A subscription that starts a second trial on the same account is cancelled, and nothing is charged for it.",
    ],
    [
      "Automatic renewal",
      "Automatic renewal. Your subscription renews automatically. At the end of each paid period, a month or a year, we charge your card the plan's price for the next one, until you cancel.",
    ],
    [
      "Notices",
      "Notices. We email you before each renewal: 30 days before an annual renewal and 7 days before a monthly one. On the monthly plan, once a year that email comes about a month before the renewal instead of 7 days. Stripe, our payment processor, emails you a reminder 7 days before your trial ends.",
    ],
    [
      "Cancelling",
      "Cancelling. You can cancel at any time. To cancel, open Settings and choose Manage subscription. If you cannot sign in, write to support@backlotter.com and we will cancel it for you. After you cancel you are not charged again, and you keep access until the end of the period you have paid for, or the end of your trial.",
    ],
    [
      "Refunds",
      "Refunds. We do not refund a payment once it is made, with three exceptions. If you delete your account, we cancel your subscription at once and refund the unused part of the period you paid for. If we end your subscription for any reason other than your breach of these Terms, or stop offering the Service, we refund the unused part of the period you paid for. And we refund where the law requires it.",
    ],
    [
      "Failed payments",
      "Failed payments. If a renewal charge fails, it is retried for 7 days, and you keep access during that time. If no retry succeeds, your subscription ends.",
    ],
    [
      "Changes to the price or to this section",
      "Changes to the price or to this section. If we change the price of your plan, we will email you 30 days before the first renewal charged at the new price. The new price never applies to a period you have already paid for, and if you cancel before that renewal you are not charged it. If we make any other material change to this section, we will email you 30 days before it takes effect.",
    ],
    [
      "When a subscription ends",
      "When a subscription ends. The features that need a subscription are hidden. Nothing you saved is deleted, and it is there again if you subscribe later.",
    ],
    [
      "Payment processing",
      "Payment processing. Payments are handled by Stripe. We do not receive or store your card number. Our Privacy Policy describes what we share with Stripe.",
    ],
  ])("states in the billing section: %s (NEU-3405)", async (_, paragraph) => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    render(<Stub initialEntries={["/terms"]} />);
    await screen.findByRole("heading", { level: 1, name: /terms of service/i });
    const paragraphs = sectionElements("4. Subscriptions and Billing").map((el) => el.textContent);
    expect(paragraphs).toContain(paragraph);
    expect(paragraphs).toHaveLength(12);
  });

  it("puts the whole renewal paragraph in bold (NEU-3405)", async () => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    render(<Stub initialEntries={["/terms"]} />);
    await screen.findByRole("heading", { level: 1, name: /terms of service/i });
    const renewal = sectionElements("4. Subscriptions and Billing").find((el) =>
      el.textContent.startsWith("Automatic renewal."),
    );
    expect(renewal).toBeDefined();
    expect(renewal?.querySelector("strong")?.textContent).toBe(renewal?.textContent);
  });

  it.each([
    ["2. Eligibility", "You must be at least 18 to buy a subscription."],
    [
      "3. Your Account",
      "You may delete your account at any time. Deleting your account cancels your subscription (see Section 4).",
    ],
    [
      "11. Termination",
      "with or without cause or notice. If you have a subscription, Section 4 says what we refund.",
    ],
    ["11. Termination", "(including Sections 4, 6, 7, 9, 10, and 12)"],
  ])("covers subscriptions in §%s (NEU-3405)", async (section, sentence) => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    render(<Stub initialEntries={["/terms"]} />);
    await screen.findByRole("heading", { level: 1, name: /terms of service/i });
    expect(sectionText(section)).toContain(sentence);
  });

  it("numbers its sections 1 to 13 with no gap (NEU-3405)", async () => {
    const Stub = createRoutesStub([{ path: "/terms", Component: TermsPage }]);
    render(<Stub initialEntries={["/terms"]} />);
    await screen.findByRole("heading", { level: 1, name: /terms of service/i });
    const numbers = screen
      .getAllByRole("heading", { level: 2 })
      .map((heading) => parseInt(heading.textContent, 10));
    expect(numbers).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]);
  });
});
