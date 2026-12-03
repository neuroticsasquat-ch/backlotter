import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AuthProvider } from "@/components/AuthContext";
import { server } from "@/test/msw/server";
import { meHandler } from "@/test/msw/me";
import { signupPolicyFails, signupPolicyHandler } from "@/test/msw/signup-policy";
import { myWaitlistHandlers } from "@/test/msw/waitlist";
import { installFakeTurnstile, type FakeTurnstile } from "@/test/turnstile";
import { Waitlist } from "./Waitlist";

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/waitlist" element={<Waitlist />} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const joinButton = () => screen.queryByRole("button", { name: /join the waitlist/i });

describe("Waitlist", () => {
  let turnstile: FakeTurnstile;

  beforeEach(() => {
    turnstile = installFakeTurnstile();
  });
  afterEach(() => turnstile.uninstall());

  it("renders the form when the waitlist is open", async () => {
    renderAt("/waitlist");
    expect(
      screen.getByRole("heading", { level: 1, name: "Get told when subscriptions open" }),
    ).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /join the waitlist/i })).toBeInTheDocument();
    expect(screen.queryByText("The waitlist is closed.")).not.toBeInTheDocument();
  });

  it("says the waitlist is closed, with a way to log in, when it is", async () => {
    server.use(signupPolicyHandler({ invite_required: true, waitlist_open: false }));
    renderAt("/waitlist");
    expect(await screen.findByText("The waitlist is closed.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /log in/i })).toHaveAttribute("href", "/login");
    expect(joinButton()).not.toBeInTheDocument();
  });

  it("shows the form when the policy read fails, the API being the backstop", async () => {
    server.use(signupPolicyFails());
    renderAt("/waitlist");
    expect(await screen.findByRole("button", { name: /join the waitlist/i })).toBeInTheDocument();
  });

  it("says ?removed=1 in a status line above the heading and the form", async () => {
    renderAt("/waitlist?removed=1");
    await screen.findByRole("button", { name: /join the waitlist/i });
    const removed = screen.getByText("You're off the waitlist. You won't get the email.");
    expect(removed).toHaveAttribute("role", "status");
    const heading = screen.getByRole("heading", { level: 1 });
    const form = joinButton()!.closest("form")!;
    // DOCUMENT_POSITION_FOLLOWING: the heading and the form come after the line.
    expect(
      removed.compareDocumentPosition(heading) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(removed.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("has no removal line without ?removed=1", async () => {
    renderAt("/waitlist");
    await screen.findByRole("button", { name: /join the waitlist/i });
    expect(screen.queryByText(/you're off the waitlist/i)).not.toBeInTheDocument();
  });

  describe("signed in (WL-19)", () => {
    it("gives an account the control and no email field", async () => {
      server.use(meHandler({ entitled: false }), ...myWaitlistHandlers().handlers);
      renderAt("/waitlist");
      expect(
        await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
      ).toBeInTheDocument();
      expect(screen.queryByLabelText(/email/i)).not.toBeInTheDocument();
      expect(joinButton()).not.toBeInTheDocument();
    });

    it("gives an entitled account the control too", async () => {
      server.use(meHandler({ entitled: true }), ...myWaitlistHandlers().handlers);
      renderAt("/waitlist");
      expect(
        await screen.findByRole("button", { name: "Tell me when subscriptions open" }),
      ).toBeInTheDocument();
    });

    it("still lets an account on the list leave once the waitlist has closed", async () => {
      server.use(
        meHandler(),
        signupPolicyHandler({ waitlist_open: false }),
        ...myWaitlistHandlers({ joined: true }).handlers,
      );
      renderAt("/waitlist");
      expect(await screen.findByRole("button", { name: "Take me off" })).toBeInTheDocument();
      expect(screen.queryByText("The waitlist is closed.")).not.toBeInTheDocument();
    });

    it("tells an account not on the list that it is closed, without a log-in link", async () => {
      server.use(
        meHandler(),
        signupPolicyHandler({ waitlist_open: false }),
        ...myWaitlistHandlers().handlers,
      );
      renderAt("/waitlist");
      expect(await screen.findByText("The waitlist is closed.")).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /log in/i })).not.toBeInTheDocument();
    });
  });
});
