import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router";

import { env } from "@/env";
import { server } from "@/test/msw/server";
import { installFakeTurnstile, TEST_TURNSTILE_TOKEN, type FakeTurnstile } from "@/test/turnstile";
import { WaitlistForm } from "./WaitlistForm";

const url = `${env.apiBaseUrl}/waitlist`;

function renderForm() {
  return render(
    <MemoryRouter>
      <WaitlistForm />
    </MemoryRouter>,
  );
}

async function join(address = "x@y.com") {
  await userEvent.type(screen.getByLabelText(/email/i), address);
  await userEvent.click(screen.getByRole("button", { name: /join the waitlist/i }));
}

describe("WaitlistForm", () => {
  let turnstile: FakeTurnstile;

  beforeEach(() => {
    turnstile = installFakeTurnstile();
  });
  afterEach(() => turnstile.uninstall());

  it("posts the address and the solved token, then says you're on the list", async () => {
    let body: unknown;
    server.use(
      http.post(url, async ({ request }) => {
        body = await request.json();
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderForm();
    await join();
    expect(await screen.findByRole("status")).toHaveTextContent(
      "You're on the list. We'll email you once, when subscriptions open.",
    );
    expect(body).toEqual({ email: "x@y.com", turnstile_token: TEST_TURNSTILE_TOKEN });
    expect(screen.queryByLabelText(/email/i)).not.toBeInTheDocument();
  });

  it.each([
    [
      403,
      { detail: "invalid_turnstile" },
      "That bot check didn't go through. Please try it again.",
    ],
    [403, { detail: "waitlist_closed" }, "The waitlist is closed."],
    [
      429,
      { detail: "rate_limited", retry_after: 120 },
      "Too many attempts from your network. Please try again in 2 minutes.",
    ],
    [
      503,
      { detail: "turnstile_unavailable" },
      "The waitlist is briefly unavailable. Please try again in a few minutes.",
    ],
  ])("answers a %i %j with its message and a fresh challenge", async (status, body, message) => {
    server.use(http.post(url, () => HttpResponse.json(body, { status })));
    renderForm();
    await waitFor(() => expect(turnstile.renderCount()).toBe(1));
    await join();
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    // Siteverify spent the token, so the widget is remounted for the retry.
    await waitFor(() => expect(turnstile.renderCount()).toBe(2));
    expect(screen.getByLabelText(/email/i)).toHaveValue("x@y.com");
  });

  it("refuses to submit before the bot check is solved", async () => {
    turnstile.uninstall();
    turnstile = installFakeTurnstile({ autoSolve: false });
    let calls = 0;
    server.use(
      http.post(url, () => {
        calls += 1;
        return new HttpResponse(null, { status: 204 });
      }),
    );
    renderForm();
    await join();
    expect(await screen.findByRole("alert")).toHaveTextContent(/not a robot/i);
    expect(calls).toBe(0);
  });

  it("explains a bot check that cannot load at all", async () => {
    turnstile.uninstall();
    turnstile = installFakeTurnstile({ autoSolve: false });
    renderForm();
    await waitFor(() => expect(turnstile.renderCount()).toBe(1));
    turnstile.fail();
    expect(await screen.findByRole("alert")).toHaveTextContent(/bot check couldn't load/i);
  });

  it("links the privacy policy", () => {
    renderForm();
    expect(screen.getByText(/one email when subscriptions open, and nothing else/i)).toBeVisible();
    expect(screen.getByRole("link", { name: "Privacy Policy" })).toHaveAttribute(
      "href",
      "/privacy",
    );
  });
});
