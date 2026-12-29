import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Routes, Route } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { server } from "@/test/msw/server";
import {
  billingOnPolicy,
  inviteOnlyPolicy,
  signupPolicyFails,
  signupPolicyHandler,
} from "@/test/msw/signup-policy";
import { meHandler } from "@/test/msw/me";
import { installFakeTurnstile, TEST_TURNSTILE_TOKEN, type FakeTurnstile } from "@/test/turnstile";
import { env } from "@/env";
import { AuthProvider } from "@/components/AuthContext";
import { Signup } from "./Signup";

function renderAt(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/signup" element={<Signup />} />
            <Route path="/" element={<div>home feed</div>} />
            <Route path="/welcome" element={<div>onboarding</div>} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
  return qc;
}

const loggedOut = () =>
  http.get(`${env.apiBaseUrl}/me`, () =>
    HttpResponse.json({ detail: "auth_required" }, { status: 401 }),
  );

const createdUser = () =>
  HttpResponse.json(
    {
      id: "u1",
      email: "x@y.com",
      display_name: "X",
      created_at: new Date().toISOString(),
      csrf_token: "test-csrf",
    },
    { status: 201 },
  );

/** Everything the form needs bar the invite code, which is optional since NEU-1345. Waits for
 *  the form itself, which renders once the signup policy has been read (WL-17). */
async function fillCommonFields() {
  await userEvent.type(await screen.findByLabelText(/email/i), "x@y.com");
  await userEvent.type(screen.getByLabelText(/username/i), "X");
  await userEvent.type(screen.getByLabelText(/password/i), "hunter2hunter2");
}

const submit = () => userEvent.click(screen.getByRole("button", { name: /sign up/i }));

describe("Signup", () => {
  let turnstile: FakeTurnstile;

  beforeEach(() => {
    turnstile = installFakeTurnstile();
  });
  afterEach(() => turnstile.uninstall());

  it("creates an account without an invite code and lands on onboarding (D-17)", async () => {
    let body: Record<string, unknown> | undefined;
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return createdUser();
      }),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    await waitFor(() => expect(screen.getByText("onboarding")).toBeInTheDocument());
    expect(body).toMatchObject({
      email: "x@y.com",
      display_name: "X",
      turnstile_token: TEST_TURNSTILE_TOKEN,
    });
    // Omitted entirely rather than sent empty — the backend validates any code it is given.
    expect(body).not.toHaveProperty("invite_code");
  });

  it("sends an invite code when the user opens the field and enters one", async () => {
    let body: Record<string, unknown> | undefined;
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return createdUser();
      }),
    );
    renderAt("/signup");
    await fillCommonFields();
    await userEvent.click(screen.getByRole("button", { name: /have an invite code/i }));
    await userEvent.type(screen.getByLabelText(/invite code/i), "comp-code");
    await submit();
    await waitFor(() => expect(screen.getByText("onboarding")).toBeInTheDocument());
    expect(body).toMatchObject({ invite_code: "comp-code" });
  });

  it("keeps the invite field collapsed until asked for", async () => {
    renderAt("/signup");
    await waitFor(() => expect(turnstile.renderCount()).toBe(1));
    expect(screen.queryByLabelText(/invite code/i)).not.toBeInTheDocument();
    const disclosure = screen.getByRole("button", { name: /have an invite code/i });
    expect(disclosure).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(disclosure);
    expect(screen.getByLabelText(/invite code/i)).toBeInTheDocument();
    expect(disclosure).toHaveAttribute("aria-expanded", "true");
  });

  it("opens and pre-fills the invite field from ?invite=", async () => {
    renderAt("/signup?invite=abc123");
    const input = await screen.findByLabelText(/invite code/i);
    expect(input).toHaveValue("abc123");
  });

  it("pre-fills email from ?email= as well", async () => {
    renderAt("/signup?invite=XYZ&email=foo%40bar.com");
    expect(await screen.findByLabelText(/invite code/i)).toHaveValue("XYZ");
    expect(screen.getByLabelText(/email/i)).toHaveValue("foo@bar.com");
  });

  it("refuses to submit before the bot check is solved", async () => {
    turnstile.uninstall();
    turnstile = installFakeTurnstile({ autoSolve: false });
    server.use(loggedOut());
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/not a robot/i);
    expect(screen.queryByText("onboarding")).not.toBeInTheDocument();
  });

  it("surfaces a refused bot check (403 invalid_turnstile) and raises a fresh challenge", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json({ detail: "invalid_turnstile" }, { status: 403 }),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/bot check didn't go through/i);
    // The token was spent by siteverify, so a retry needs a new widget, not the old token.
    await waitFor(() => expect(turnstile.renderCount()).toBe(2));
  });

  it("surfaces a bad invite (403 invalid_invite) distinctly from a bad bot check", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json({ detail: "invalid_invite" }, { status: 403 }),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await userEvent.click(screen.getByRole("button", { name: /have an invite code/i }));
    await userEvent.type(screen.getByLabelText(/invite code/i), "bogus");
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/invite code is invalid/i);
  });

  it("surfaces email_in_use (409)", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json({ detail: "email_in_use" }, { status: 409 }),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/already registered/i);
  });

  it("turns a 429 into a wait in minutes", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json(
          { detail: "rate_limited", bucket: "signup", retry_after: 90 },
          { status: 429, headers: { "Retry-After": "90" } },
        ),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /too many signup attempts.*try again in 2 minutes/i,
    );
  });

  it("turns a 429 under a minute into a wait in seconds", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json(
          { detail: "rate_limited", bucket: "signup", retry_after: 30 },
          { status: 429, headers: { "Retry-After": "30" } },
        ),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/try again in 30 seconds/i);
  });

  it("tells the user to retry when Turnstile itself is down (503)", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json({ detail: "turnstile_unavailable" }, { status: 503 }),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/briefly unavailable/i);
  });

  it("keeps saying the bot check couldn't load when submit is attempted anyway", async () => {
    turnstile.uninstall();
    turnstile = installFakeTurnstile({ autoSolve: false });
    server.use(loggedOut());
    renderAt("/signup");
    await waitFor(() => expect(turnstile.renderCount()).toBe(1));
    turnstile.fail();
    await fillCommonFields();
    await submit();
    // Not downgraded to "complete the check below", which would point at a widget the user
    // has no way to complete.
    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't load/i);
  });

  it("asks for an invite instead of blaming one when signup is closed (403, none entered)", async () => {
    server.use(
      loggedOut(),
      http.post(`${env.apiBaseUrl}/auth/signup`, () =>
        HttpResponse.json({ detail: "invalid_invite" }, { status: 403 }),
      ),
    );
    renderAt("/signup");
    await fillCommonFields();
    await submit();
    expect(await screen.findByRole("alert")).toHaveTextContent(/invite-only right now/i);
    // And the field is opened so there is somewhere to put the code being asked for.
    expect(screen.getByLabelText(/invite code/i)).toBeInTheDocument();
  });

  it("explains a bot check that cannot load at all", async () => {
    turnstile.uninstall();
    turnstile = installFakeTurnstile({ autoSolve: false });
    server.use(loggedOut());
    renderAt("/signup");
    await waitFor(() => expect(turnstile.renderCount()).toBe(1));
    turnstile.fail();
    expect(await screen.findByRole("alert")).toHaveTextContent(/bot check couldn't load/i);
  });

  it("shows the open-signup heading and no invite-only line when invite_required is false", async () => {
    // The default policy is open signup (`test/msw/handlers.ts`).
    renderAt("/signup");
    expect(
      await screen.findByRole("heading", { name: /create your backlotter account/i }),
    ).toBeInTheDocument();
    await waitFor(() => expect(turnstile.renderCount()).toBe(1));
    expect(screen.queryByText(/invite-only/i)).not.toBeInTheDocument();
  });

  it("renders today's form when the policy read fails (WL-17)", async () => {
    server.use(signupPolicyFails());
    renderAt("/signup");
    expect(
      await screen.findByRole("heading", { name: /create your backlotter account/i }),
    ).toBeInTheDocument();
    // A failed read never shows the waitlist: whether it is open is unknown.
    expect(screen.queryByRole("button", { name: /join the waitlist/i })).not.toBeInTheDocument();
    expect(screen.getByLabelText(/email/i)).toBeInTheDocument();
    // Today's optional disclosure, not the invite-only page's required field.
    expect(screen.getByRole("button", { name: /have an invite code/i })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });

  describe("under invite-only signup (WL-18)", () => {
    beforeEach(() => server.use(inviteOnlyPolicy()));

    it("says invite-only and offers no account form until there is a code", async () => {
      // Waitlist closed, so the page holds no form at all — and no bot check to pass.
      server.use(signupPolicyHandler({ invite_required: true, waitlist_open: false }));
      renderAt("/signup");
      expect(
        await screen.findByRole("heading", { name: /backlotter is invite-only right now/i }),
      ).toBeInTheDocument();
      expect(
        screen.getByText(/new accounts need an invite code while we build the subscription/i),
      ).toBeInTheDocument();
      expect(screen.queryByLabelText(/email/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/username/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
      // No bot check to pass before being told.
      expect(turnstile.renderCount()).toBe(0);
      expect(screen.getByRole("link", { name: /log in/i })).toHaveAttribute("href", "/login");
    });

    it("offers the waitlist form when the waitlist is open (WL-18)", async () => {
      renderAt("/signup");
      expect(
        await screen.findByRole("heading", { name: "Get one email when subscriptions open." }),
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /join the waitlist/i })).toBeInTheDocument();
      // The waitlist's address, not the account form's.
      expect(screen.getByLabelText("Email")).toBeInTheDocument();
      expect(screen.queryByLabelText(/username/i)).not.toBeInTheDocument();
      expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
    });

    it("offers no waitlist form when the waitlist is closed", async () => {
      server.use(signupPolicyHandler({ invite_required: true, waitlist_open: false }));
      renderAt("/signup");
      expect(
        await screen.findByRole("heading", { name: /backlotter is invite-only right now/i }),
      ).toBeInTheDocument();
      expect(screen.queryByText(/get one email when subscriptions open/i)).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /join the waitlist/i })).not.toBeInTheDocument();
    });

    it("offers Subscribe in place of the waitlist form when billing is on (SB-15)", async () => {
      server.use(loggedOut(), billingOnPolicy());
      renderAt("/signup");

      expect(await screen.findByRole("link", { name: "Subscribe" })).toHaveAttribute(
        "href",
        "/subscribe",
      );
      expect(screen.queryByText(/get one email when subscriptions open/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/while we build the subscription/i)).not.toBeInTheDocument();
      expect(turnstile.renderCount()).toBe(0);
      // The invite form is as it was.
      await userEvent.click(screen.getByRole("button", { name: /have an invite code/i }));
      expect(screen.getByLabelText(/invite code/i)).toBeInTheDocument();
    });

    it("does not offer Subscribe to an entitled reader", async () => {
      server.use(meHandler({ entitled: true }), billingOnPolicy());
      const qc = renderAt("/signup");

      expect(
        await screen.findByText(/an account comes with the subscription/i),
      ).toBeInTheDocument();
      await waitFor(() => expect(qc.getQueryState(["me"])?.status).toBe("success"));
      expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
      expect(screen.queryByText(/get one email when subscriptions open/i)).not.toBeInTheDocument();
    });

    it("carries an entered code to the account form on Continue, without calling the API", async () => {
      let signupCalls = 0;
      server.use(
        http.post(`${env.apiBaseUrl}/auth/signup`, () => {
          signupCalls += 1;
          return createdUser();
        }),
      );
      renderAt("/signup");
      await userEvent.click(await screen.findByRole("button", { name: /have an invite code/i }));
      await userEvent.type(screen.getByLabelText(/invite code/i), "comp-code");
      await userEvent.click(screen.getByRole("button", { name: /continue/i }));

      expect(
        await screen.findByRole("heading", { name: /create your backlotter account/i }),
      ).toBeInTheDocument();
      const code = screen.getByLabelText(/invite code/i);
      expect(code).toHaveValue("comp-code");
      expect(code).toBeVisible();
      expect(code).toBeRequired();
      // A visible field, not today's disclosure.
      expect(
        screen.queryByRole("button", { name: /have an invite code/i }),
      ).not.toBeInTheDocument();
      expect(signupCalls).toBe(0);
    });

    it("goes straight to the account form with the code from ?invite=", async () => {
      renderAt("/signup?invite=abc&email=foo%40bar.com");
      const code = await screen.findByLabelText(/invite code/i);
      expect(code).toHaveValue("abc");
      expect(code).toBeRequired();
      expect(
        screen.getByRole("heading", { name: /create your backlotter account/i }),
      ).toBeInTheDocument();
      expect(screen.getByLabelText(/email/i)).toHaveValue("foo@bar.com");
    });

    it("sends the carried code with the signup", async () => {
      let body: Record<string, unknown> | undefined;
      server.use(
        loggedOut(),
        http.post(`${env.apiBaseUrl}/auth/signup`, async ({ request }) => {
          body = (await request.json()) as Record<string, unknown>;
          return createdUser();
        }),
      );
      renderAt("/signup?invite=abc");
      await fillCommonFields();
      await submit();
      await waitFor(() => expect(screen.getByText("onboarding")).toBeInTheDocument());
      expect(body).toMatchObject({ invite_code: "abc" });
    });
  });
});
