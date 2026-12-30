import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import SupportPage, { meta } from "@/routes/support";

function renderPage() {
  const Stub = createRoutesStub([{ path: "/support", Component: SupportPage }]);
  return render(<Stub initialEntries={["/support"]} />);
}

describe("support route meta", () => {
  it("sets a Support title and a canonical link", () => {
    const tags = meta({
      location: { pathname: "/support" },
    } as unknown as Parameters<typeof meta>[0]);
    expect(tags).toContainEqual({ title: "Support — backlotter" });
    expect(tags.some((t) => "tagName" in t && t.tagName === "link" && t.rel === "canonical")).toBe(
      true,
    );
  });
});

describe("support page", () => {
  // The approved wording, verbatim (NEU-3406, D-3).
  it("says how to reach a person, and the four things people write about", async () => {
    const { container } = renderPage();
    expect(await screen.findByRole("heading", { level: 1, name: "Support" })).toBeInTheDocument();
    expect([...container.querySelectorAll("p")].map((p) => p.textContent)).toEqual([
      "Write to support@backlotter.com and a person will answer. Please write from the address your account uses, so we can find it.",
      "Cancelling a subscription. Open Settings and choose Manage subscription. If you can't sign in, write to us and we will cancel it for you.",
      "Can't sign in. Ask for a new password link. If the email doesn't arrive, write to us.",
      "Paid but got no email. Check your spam folder. If it isn't there, the address typed at checkout may be wrong: write to us with the address you meant to use and the date you paid.",
      "Your data. Requests about your personal data go to privacy@backlotter.com. See the privacy policy.",
    ]);
  });

  it.each([
    ["support@backlotter.com", "mailto:support@backlotter.com"],
    ["Settings", "/me/settings"],
    ["Ask for a new password link", "/forgot"],
    ["privacy@backlotter.com", "mailto:privacy@backlotter.com"],
    ["privacy policy", "/privacy"],
  ])("links %s to %s", async (name, href) => {
    renderPage();
    expect(await screen.findByRole("link", { name })).toHaveAttribute("href", href);
  });
});
