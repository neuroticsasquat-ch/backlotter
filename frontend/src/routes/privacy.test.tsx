import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import PrivacyPage, { meta } from "@/routes/privacy";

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
    expect(screen.getByText(/last updated: 2026-12-02/i)).toBeInTheDocument();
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

  // WL-24: each sentence lands verbatim, in the section the project spec names.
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
  ])("covers the waitlist in §%s (WL-24, NEU-2629)", async (section, sentence) => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    render(<Stub initialEntries={["/privacy"]} />);
    await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
    const heading = screen.getByRole("heading", { level: 2, name: section });
    let text = "";
    for (
      let el = heading.nextElementSibling;
      el && el.tagName !== "H2";
      el = el.nextElementSibling
    ) {
      text += el.textContent;
    }
    expect(text).toContain(sentence);
  });

  it("routes privacy requests to privacy@ (NEU-1569)", async () => {
    const Stub = createRoutesStub([{ path: "/privacy", Component: PrivacyPage }]);
    const { container } = render(<Stub initialEntries={["/privacy"]} />);
    await screen.findByRole("heading", { level: 1, name: /privacy policy/i });
    expect(container.querySelector('a[href="mailto:privacy@backlotter.com"]')).not.toBeNull();
    expect(container.textContent).not.toMatch(/support@backlotter\.com/);
  });
});
