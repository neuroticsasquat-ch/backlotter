import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { toast } from "sonner";
import { MemoryRouter, Routes, Route } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { server } from "@/test/msw/server";
import { env } from "@/env";
import { AuthProvider } from "@/components/AuthContext";
import { makeAuthedUser, meHandler, unauthMeHandler } from "@/test/msw/me";
import { billingOnPolicy, inviteOnlyPolicy, signupPolicyHandler } from "@/test/msw/signup-policy";
import { signupPolicyKey } from "@/api/signup-policy";
import { Login } from "./Login";

let qc: QueryClient;
function renderAt(path: string) {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/" element={<div>home feed</div>} />
            <Route path="/welcome" element={<div>onboarding</div>} />
            <Route path="/me/settings" element={<div>settings page</div>} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("Login", () => {
  it("logs in and redirects to the home feed", async () => {
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () =>
        HttpResponse.json({ detail: "auth_required" }, { status: 401 }),
      ),
      http.post(`${env.apiBaseUrl}/auth/login`, () =>
        HttpResponse.json({
          id: "u1",
          email: "a@b.com",
          display_name: "A",
          created_at: new Date().toISOString(),
          csrf_token: "test-csrf",
        }),
      ),
    );
    renderAt("/login");
    await userEvent.type(screen.getByLabelText(/email/i), "a@b.com");
    await userEvent.type(screen.getByLabelText(/password/i), "hunter2hunter2");
    await userEvent.click(screen.getByRole("button", { name: /log in/i }));
    await waitFor(() => expect(screen.getByText("home feed")).toBeInTheDocument());
  });

  it("honours the ?next= redirect parameter", async () => {
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () =>
        HttpResponse.json({ detail: "auth_required" }, { status: 401 }),
      ),
      http.post(`${env.apiBaseUrl}/auth/login`, () =>
        HttpResponse.json({
          id: "u1",
          email: "a@b.com",
          display_name: "A",
          created_at: new Date().toISOString(),
          csrf_token: "test-csrf",
        }),
      ),
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/login?next=%2F"]}>
            <Routes>
              <Route path="/login" element={<Login />} />
              <Route path="/" element={<div>home page</div>} />
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>,
    );
    await userEvent.type(screen.getByLabelText(/email/i), "a@b.com");
    await userEvent.type(screen.getByLabelText(/password/i), "hunter2hunter2");
    await userEvent.click(screen.getByRole("button", { name: /log in/i }));
    await waitFor(() => expect(screen.getByText("home page")).toBeInTheDocument());
  });

  it("shows an error message on invalid credentials", async () => {
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () =>
        HttpResponse.json({ detail: "auth_required" }, { status: 401 }),
      ),
      http.post(`${env.apiBaseUrl}/auth/login`, () =>
        HttpResponse.json({ detail: "invalid_credentials" }, { status: 401 }),
      ),
    );
    renderAt("/login");
    await userEvent.type(screen.getByLabelText(/email/i), "a@b.com");
    await userEvent.type(screen.getByLabelText(/password/i), "wrong");
    await userEvent.click(screen.getByRole("button", { name: /log in/i }));
    await waitFor(() => expect(screen.getByText(/incorrect/i)).toBeInTheDocument());
  });

  it("shows the backlotter brand in the heading", () => {
    renderAt("/login");
    expect(screen.getByRole("heading", { name: /log in to backlotter/i })).toBeInTheDocument();
  });
});

/** A `/auth/login` that answers with a whole account, so a test can say what `entitled` and
 *  `onboarded` are — the older cases above post a minimal payload and get `undefined`, which
 *  is the unentitled path and is what they mean. */
const loginAs = (opts: { entitled: boolean; onboarded?: boolean }) =>
  http.post(`${env.apiBaseUrl}/auth/login`, () =>
    HttpResponse.json(makeAuthedUser({ entitled: opts.entitled, onboarded: opts.onboarded })),
  );

const loggedOutMe = () =>
  http.get(`${env.apiBaseUrl}/me`, () =>
    HttpResponse.json({ detail: "auth_required" }, { status: 401 }),
  );

/** Counts reads of the follow list. Sign-in decides its landing from the reply alone (IO-10),
 *  so every landing test asserts this stays at zero — an empty list here would otherwise make
 *  a regression to the old follows-based rule pass. */
const followsReads = () => {
  const reads = { count: 0 };
  const handler = http.get(`${env.apiBaseUrl}/me/follows`, () => {
    reads.count += 1;
    return HttpResponse.json({ items: [] });
  });
  return { handler, reads };
};

const signIn = async () => {
  await userEvent.type(screen.getByLabelText(/email/i), "a@b.com");
  await userEvent.type(screen.getByLabelText(/password/i), "hunter2hunter2");
  await userEvent.click(screen.getByRole("button", { name: /log in/i }));
};

describe("Login landing (IO-10)", () => {
  it.each([
    ["an entitled account that has not finished the steps", true, false, "onboarding"],
    ["an entitled account that has finished them, even following nothing", true, true, "home feed"],
    ["an account without a grant (D-41)", false, false, "home feed"],
  ])("lands %s on the right page", async (_, entitled, onboarded, landing) => {
    const follows = followsReads();
    server.use(loggedOutMe(), loginAs({ entitled, onboarded }), follows.handler);
    renderAt("/login");
    await signIn();

    await waitFor(() => expect(screen.getByText(landing)).toBeInTheDocument());
    expect(follows.reads.count).toBe(0);
  });

  it.each([
    [true, false],
    [true, true],
    [false, false],
  ])(
    "keeps an explicit ?next= ahead of the landing (entitled %s, onboarded %s)",
    async (entitled, onboarded) => {
      server.use(loggedOutMe(), loginAs({ entitled, onboarded }));
      renderAt("/login?next=%2Fme%2Fsettings");
      await signIn();

      await waitFor(() => expect(screen.getByText("settings page")).toBeInTheDocument());
    },
  );
});

describe("Login — the return address (FT-19)", () => {
  it.each(["//evil.example", "https://evil.example", "/\\evil"])(
    "lands on the default page when ?next= is %s, which leaves the site",
    async (next) => {
      server.use(loggedOutMe(), loginAs({ entitled: true, onboarded: false }));
      renderAt(`/login?next=${encodeURIComponent(next)}`);
      await signIn();

      expect(await screen.findByText("onboarding")).toBeInTheDocument();
    },
  );

  it("carries it to signup", async () => {
    renderAt("/login?next=%2Ffilm%2Fx");
    await waitFor(() => expect(qc.getQueryState(signupPolicyKey)?.status).toBe("success"));
    expect(screen.getByRole("link", { name: /^sign up$/i })).toHaveAttribute(
      "href",
      "/signup?next=%2Ffilm%2Fx",
    );
  });

  it("carries it to signup for an invitee too", async () => {
    server.use(inviteOnlyPolicy());
    renderAt("/login?next=%2Ffilm%2Fx");
    expect(await screen.findByRole("link", { name: /create your account/i })).toHaveAttribute(
      "href",
      "/signup?next=%2Ffilm%2Fx",
    );
  });

  it("does not pass on one that leaves the site", async () => {
    renderAt("/login?next=%2F%2Fevil.example");
    expect(screen.getByRole("link", { name: /^sign up$/i })).toHaveAttribute("href", "/signup");
  });
});

/** The 409 `/auth/login` answers for an account pending deletion with the right password
 *  (AM-15). */
const pendingLogin = () =>
  http.post(`${env.apiBaseUrl}/auth/login`, () =>
    HttpResponse.json(
      { detail: "account_pending_deletion", purge_after: "2026-12-13T12:00:00Z" },
      { status: 409 },
    ),
  );

describe("Login — an account pending deletion (AM-21)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("replaces the form with a restore panel naming the date", async () => {
    server.use(loggedOutMe(), pendingLogin());
    renderAt("/login");
    await signIn();

    expect(
      await screen.findByText(
        "This account is scheduled for deletion on Dec 13, 2026. Restore it?",
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Restore account" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not now" })).toBeInTheDocument();
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/something went wrong/i)).not.toBeInTheDocument();
  });

  it("restores with the credentials the form held, lands as a login does, and says so once", async () => {
    const success = vi.spyOn(toast, "success");
    const seen: unknown[] = [];
    server.use(
      loggedOutMe(),
      pendingLogin(),
      http.post(`${env.apiBaseUrl}/auth/restore`, async ({ request }) => {
        seen.push(await request.json());
        return HttpResponse.json(makeAuthedUser({ entitled: true, onboarded: false }));
      }),
    );
    renderAt("/login");
    await signIn();

    await userEvent.click(await screen.findByRole("button", { name: "Restore account" }));

    // The landing a login with the same account gets: entitled, not onboarded → `/welcome`.
    await waitFor(() => expect(screen.getByText("onboarding")).toBeInTheDocument());
    expect(seen).toEqual([{ email: "a@b.com", password: "hunter2hunter2" }]);
    expect(success).toHaveBeenCalledTimes(1);
    expect(success.mock.calls[0][0]).toMatch(/will not be deleted/i);
  });

  it("returns to an empty form on Not now", async () => {
    server.use(loggedOutMe(), pendingLogin());
    renderAt("/login");
    await signIn();

    await userEvent.click(await screen.findByRole("button", { name: "Not now" }));

    expect(screen.getByLabelText(/email/i)).toHaveValue("");
    expect(screen.getByLabelText(/password/i)).toHaveValue("");
    expect(screen.queryByText(/scheduled for deletion/i)).not.toBeInTheDocument();
  });

  it("keeps the generic error for a 409 that is not a pending deletion", async () => {
    server.use(
      loggedOutMe(),
      http.post(`${env.apiBaseUrl}/auth/login`, () =>
        HttpResponse.json({ detail: "something_else" }, { status: 409 }),
      ),
    );
    renderAt("/login");
    await signIn();

    expect(await screen.findByText(/something went wrong/i)).toBeInTheDocument();
  });

  describe("the signup line (WL-18)", () => {
    it("offers the waitlist, then the invitee's way in, when invite-only with the waitlist open", async () => {
      server.use(inviteOnlyPolicy());
      renderAt("/login");

      const waitlist = await screen.findByRole("link", { name: /join the waitlist/i });
      expect(waitlist).toHaveAttribute("href", "/waitlist");
      expect(waitlist.parentElement).toHaveTextContent(
        "New here? backlotter is invite-only right now. Join the waitlist",
      );
      const invitee = screen.getByRole("link", { name: /create your account/i });
      expect(invitee).toHaveAttribute("href", "/signup");
      expect(invitee.parentElement).toHaveTextContent("Have an invite? Create your account");
      // The waitlist line comes first.
      expect(waitlist.compareDocumentPosition(invitee) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
        Node.DOCUMENT_POSITION_FOLLOWING,
      );
      expect(screen.queryByRole("link", { name: /^sign up$/i })).not.toBeInTheDocument();
    });

    it("points only an invitee at /signup when invite-only with the waitlist closed", async () => {
      server.use(signupPolicyHandler({ invite_required: true, waitlist_open: false }));
      renderAt("/login");

      const link = await screen.findByRole("link", { name: /create your account/i });
      expect(link).toHaveAttribute("href", "/signup");
      expect(link.parentElement).toHaveTextContent("Have an invite? Create your account");
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
      expect(screen.queryByText(/new here\?/i)).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /^sign up$/i })).not.toBeInTheDocument();
    });

    it("offers Subscribe in the waitlist's place when billing is on (SB-15)", async () => {
      server.use(unauthMeHandler(), billingOnPolicy());
      renderAt("/login");

      const subscribe = await screen.findByRole("link", { name: "Subscribe" });
      expect(subscribe).toHaveAttribute("href", "/subscribe");
      expect(subscribe.parentElement).toHaveTextContent("New here? Subscribe");
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
      expect(screen.queryByText(/invite-only/i)).not.toBeInTheDocument();
      // The invitee's way in stays: it is how a comped person gets an account (SB-7).
      expect(screen.getByRole("link", { name: /create your account/i })).toHaveAttribute(
        "href",
        "/signup",
      );
    });

    it("offers Subscribe with the waitlist closed too, as it is after launch", async () => {
      server.use(
        unauthMeHandler(),
        signupPolicyHandler({ invite_required: true, waitlist_open: false, billing_enabled: true }),
      );
      renderAt("/login");

      expect(await screen.findByRole("link", { name: "Subscribe" })).toBeInTheDocument();
    });

    it("does not offer Subscribe to an entitled reader", async () => {
      server.use(meHandler({ entitled: true }), billingOnPolicy());
      renderAt("/login");

      await screen.findByRole("link", { name: /create your account/i });
      await waitFor(() => expect(qc.getQueryState(["me"])?.status).toBe("success"));
      expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
    });

    it("offers no Subscribe while the account is unknown, as it may be an entitled one", async () => {
      server.use(
        http.get(`${env.apiBaseUrl}/me`, () => HttpResponse.json({}, { status: 500 })),
        billingOnPolicy(),
      );
      renderAt("/login");

      await screen.findByRole("link", { name: /create your account/i });
      await waitFor(() => expect(qc.getQueryState(["me"])?.status).toBe("error"));
      expect(screen.queryByRole("link", { name: "Subscribe" })).not.toBeInTheDocument();
    });

    it('keeps "New here? Sign up" when signup is open', async () => {
      renderAt("/login");
      // Wait for the policy to be read, so this is the open answer and not the loading one:
      // the loading state renders "Sign up" too.
      await waitFor(() => expect(qc.getQueryState(signupPolicyKey)?.status).toBe("success"));
      expect(screen.getByRole("link", { name: /^sign up$/i })).toHaveAttribute("href", "/signup");
      expect(screen.getByText(/new here\?/i)).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: /create your account/i })).not.toBeInTheDocument();
      // Open signup is today's line alone, even with the waitlist open.
      expect(screen.queryByRole("link", { name: /join the waitlist/i })).not.toBeInTheDocument();
    });

    it('keeps "New here? Sign up" when the policy read fails (WL-17)', async () => {
      let read = false;
      server.use(
        http.get(`${env.apiBaseUrl}/auth/signup-policy`, () => {
          read = true;
          return HttpResponse.json({ detail: "internal_error" }, { status: 500 });
        }),
      );
      renderAt("/login");
      await waitFor(() => expect(read).toBe(true));
      expect(screen.getByRole("link", { name: /^sign up$/i })).toHaveAttribute("href", "/signup");
      expect(screen.queryByRole("link", { name: /create your account/i })).not.toBeInTheDocument();
    });
  });
});
