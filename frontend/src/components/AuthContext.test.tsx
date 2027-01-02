import { describe, expect, it } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { server } from "@/test/msw/server";
import { meHandler, unauthMeHandler } from "@/test/msw/me";
import { env } from "@/env";
import { getCsrfToken } from "@/api/client";
import {
  activeImportKey,
  followsKey,
  sessionsKey,
  settingsKey,
  timelineKey,
} from "@/api/query-keys";
import { readTimelineHint, writeTimelineHint } from "@/lib/timeline-hint";
import { AuthProvider, useAuth } from "./AuthContext";

const AUTHED_USER = {
  id: "u1",
  email: "alice@example.com",
  display_name: "Alice",
  is_admin: false,
  email_verified: false,
  entitled: true,
  entitled_until: "2099-03-01T23:59:59Z",
  onboarded: false,
  follow_limit: null,
  subscription: null,
  created_at: new Date().toISOString(),
  csrf_token: "tok-abc",
};

/** The same account once its address is confirmed, which is when it has a timeline to hint at. */
const VERIFIED_USER = { ...AUTHED_USER, email_verified: true };

function ProbeUser() {
  const { user, loading } = useAuth();
  if (loading) return <div>loading</div>;
  return <div>{user ? user.email : "anon"}</div>;
}

/** `email_verified` rides every authed response, not just `/me` — the banner reads it off
 *  the context straight after login, with no second round trip. */
function ProbeVerified() {
  const { user } = useAuth();
  if (!user) return null;
  return <div>verified: {String(user.email_verified)}</div>;
}

/** `entitled` is the flag every gated surface branches on (D-41). Like `email_verified` it
 *  rides every authed response, so a grant takes effect on the next `/me` without a sign-out. */
function ProbeEntitled() {
  const { user } = useAuth();
  if (!user) return null;
  return <div>entitled: {String(user.entitled)}</div>;
}

function LoginButton() {
  const { login } = useAuth();
  return <button onClick={() => login("alice@example.com", "password123")}>login</button>;
}

function LogoutButton() {
  const { logout } = useAuth();
  return <button onClick={() => logout()}>logout</button>;
}

function renderWithProviders(
  node: React.ReactNode,
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  return render(
    <QueryClientProvider client={qc}>
      <AuthProvider>{node}</AuthProvider>
    </QueryClientProvider>,
  );
}

describe("AuthContext", () => {
  it("treats 401 from /me as anonymous (unauthenticated bootstrap)", async () => {
    // Default handler in handlers.ts returns 401; no override needed.
    renderWithProviders(<ProbeUser />);
    await waitFor(() => expect(screen.getByText("anon")).toBeInTheDocument());
  });

  // Otherwise the next reader on this tab has the last one's review list restored on `/welcome`
  // and announced on the timeline (NEU-1452).
  it("drops the open import on logout", async () => {
    server.use(
      meHandler({ entitled: true }),
      http.post(`${env.apiBaseUrl}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(activeImportKey, { id: "job" });
    renderWithProviders(<LogoutButton />, qc);

    await userEvent.click(await screen.findByRole("button", { name: "logout" }));

    await waitFor(() => expect(qc.getQueryState(activeImportKey)).toBeUndefined());
  });

  it("populates user after successful login", async () => {
    server.use(http.post(`${env.apiBaseUrl}/auth/login`, () => HttpResponse.json(AUTHED_USER)));

    renderWithProviders(
      <>
        <ProbeUser />
        <LoginButton />
      </>,
    );

    // Wait for bootstrap to settle (shows "anon" while /me returns 401)
    await waitFor(() => expect(screen.getByText("anon")).toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: "login" }));

    await waitFor(() => expect(screen.getByText("alice@example.com")).toBeInTheDocument());
  });

  it("carries email_verified from the login reply, without re-reading /me", async () => {
    server.use(http.post(`${env.apiBaseUrl}/auth/login`, () => HttpResponse.json(AUTHED_USER)));

    renderWithProviders(
      <>
        <ProbeVerified />
        <LoginButton />
      </>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "login" }));

    expect(await screen.findByText("verified: false")).toBeInTheDocument();
  });

  it("reflects a verified address from /me", async () => {
    server.use(meHandler({ email_verified: true }));
    renderWithProviders(<ProbeVerified />);
    expect(await screen.findByText("verified: true")).toBeInTheDocument();
  });

  it("exposes entitled: false for a free account", async () => {
    server.use(meHandler());
    renderWithProviders(<ProbeEntitled />);
    expect(await screen.findByText("entitled: false")).toBeInTheDocument();
  });

  it("exposes entitled: true for a granted account", async () => {
    server.use(meHandler({ entitled: true }));
    renderWithProviders(<ProbeEntitled />);
    expect(await screen.findByText("entitled: true")).toBeInTheDocument();
  });

  it("carries entitled from the login reply, without re-reading /me", async () => {
    server.use(http.post(`${env.apiBaseUrl}/auth/login`, () => HttpResponse.json(AUTHED_USER)));

    renderWithProviders(
      <>
        <ProbeEntitled />
        <LoginButton />
      </>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "login" }));

    expect(await screen.findByText("entitled: true")).toBeInTheDocument();
  });
});

/** The timeline hint is written only where `["me"]` is written from a resolved account
 *  (NEU-1468, D-1468.2), so it can never run ahead of what the API said. */
describe("AuthContext — the timeline hint", () => {
  const hinted = () => readTimelineHint(document.cookie);

  it.each([false, true])(
    "writes the hint when /me answers a verified account, entitled: %s",
    async (entitled) => {
      server.use(meHandler({ entitled }));
      renderWithProviders(<ProbeEntitled />);
      await screen.findByText(`entitled: ${entitled}`);
      expect(hinted()).toBe(true);
    },
  );

  it("clears the hint when /me answers an unverified account, entitled or not", async () => {
    writeTimelineHint(VERIFIED_USER);
    server.use(meHandler({ entitled: true, email_verified: false }));
    renderWithProviders(<ProbeVerified />);
    await screen.findByText("verified: false");
    await waitFor(() => expect(hinted()).toBe(false));
  });

  it("clears the hint when /me answers 401", async () => {
    writeTimelineHint(VERIFIED_USER);
    server.use(unauthMeHandler());
    renderWithProviders(<ProbeUser />);
    await screen.findByText("anon");
    expect(hinted()).toBe(false);
  });

  it("leaves the hint alone when /me fails for any other reason", async () => {
    // An errored read proves nothing either way; clearing on a 500 would flash the global feed
    // at a subscriber on their next load for no reason of theirs.
    writeTimelineHint(VERIFIED_USER);
    server.use(
      http.get(`${env.apiBaseUrl}/me`, () =>
        HttpResponse.json({ detail: "boom" }, { status: 500 }),
      ),
    );
    function ProbeError() {
      const { loading, resolving } = useAuth();
      return <div>{loading || resolving ? "pending" : "settled"}</div>;
    }
    renderWithProviders(<ProbeError />);
    await screen.findByText("settled");
    expect(hinted()).toBe(true);
  });

  it("clears the hint on logout", async () => {
    server.use(
      meHandler({ entitled: true }),
      http.post(`${env.apiBaseUrl}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
    );
    renderWithProviders(
      <>
        <ProbeEntitled />
        <LogoutButton />
      </>,
    );
    await screen.findByText("entitled: true");
    expect(hinted()).toBe(true);

    await userEvent.click(screen.getByRole("button", { name: "logout" }));

    await waitFor(() => expect(hinted()).toBe(false));
  });

  it("writes the hint for a verified login before login() resolves", async () => {
    // `/login` navigates to `/` as soon as this resolves, and the public layout's loader for that
    // navigation must already see the cookie, or the landing flashes the global feed.
    server.use(http.post(`${env.apiBaseUrl}/auth/login`, () => HttpResponse.json(VERIFIED_USER)));
    let hintAtResolve: boolean | undefined;
    function LoginAndRecord() {
      const { login } = useAuth();
      return (
        <button
          onClick={async () => {
            await login("alice@example.com", "password123");
            hintAtResolve = hinted();
          }}
        >
          login
        </button>
      );
    }
    renderWithProviders(<LoginAndRecord />);

    await userEvent.click(await screen.findByRole("button", { name: "login" }));

    await waitFor(() => expect(hintAtResolve).toBe(true));
  });

  it("clears the hint for a login to an account that is not verified", async () => {
    writeTimelineHint(VERIFIED_USER);
    server.use(
      http.post(`${env.apiBaseUrl}/auth/login`, () =>
        HttpResponse.json({ ...AUTHED_USER, email_verified: false }),
      ),
    );
    renderWithProviders(
      <>
        <ProbeVerified />
        <LoginButton />
      </>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "login" }));

    await screen.findByText("verified: false");
    expect(hinted()).toBe(false);
  });
});

describe("AuthContext — signing out by logout or by deletion (AM-20)", () => {
  function DeleteButton() {
    const { deleteAccount } = useAuth();
    return <button onClick={() => deleteAccount("password123", () => {})}>deleteAccount</button>;
  }

  // One shared function clears the tab for both, so both must leave the same state behind.
  it.each([
    { name: "logout", Button: LogoutButton },
    { name: "deleteAccount", Button: DeleteButton },
  ])(
    "$name forgets the account, its CSRF token, its hint and its cached reads",
    async ({ name, Button }) => {
      server.use(
        meHandler({ entitled: true }),
        http.post(`${env.apiBaseUrl}/auth/logout`, () => new HttpResponse(null, { status: 204 })),
        http.delete(`${env.apiBaseUrl}/me`, () =>
          HttpResponse.json({ purge_after: "2026-12-13T12:00:00Z" }),
        ),
      );
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      qc.setQueryData(timelineKey, { items: [] });
      qc.setQueryData(activeImportKey, { id: "job" });
      qc.setQueryData(sessionsKey, { items: [] });
      qc.setQueryData(settingsKey, { ical_token: "tok" });
      qc.setQueryData(followsKey, { items: [] });
      renderWithProviders(
        <>
          <ProbeUser />
          <Button />
        </>,
        qc,
      );
      await screen.findByText("a@b.com");
      expect(getCsrfToken()).toBe("test-csrf");
      expect(readTimelineHint(document.cookie)).toBe(true);

      await userEvent.click(screen.getByRole("button", { name }));

      await screen.findByText("anon");
      expect(getCsrfToken()).toBeNull();
      expect(readTimelineHint(document.cookie)).toBe(false);
      expect(qc.getQueryState(timelineKey)).toBeUndefined();
      expect(qc.getQueryState(activeImportKey)).toBeUndefined();
      expect(qc.getQueryState(sessionsKey)).toBeUndefined();
      expect(qc.getQueryState(settingsKey)).toBeUndefined();
      expect(qc.getQueryState(followsKey)).toBeUndefined();
    },
  );

  it("deleteAccount hands the purge date to the caller before it signs the tab out", async () => {
    const seen: unknown[] = [];
    server.use(
      meHandler(),
      http.delete(`${env.apiBaseUrl}/me`, async ({ request }) => {
        seen.push(await request.json());
        return HttpResponse.json({ purge_after: "2026-12-13T12:00:00Z" });
      }),
    );
    let answer: string | undefined;
    let signedInWhenLeaving: boolean | undefined;
    function DeleteAndRecord() {
      const { deleteAccount } = useAuth();
      return (
        <button
          onClick={() =>
            deleteAccount("password123", (purgeAfter) => {
              answer = purgeAfter;
              signedInWhenLeaving = getCsrfToken() !== null;
            })
          }
        >
          delete
        </button>
      );
    }
    renderWithProviders(
      <>
        <ProbeUser />
        <DeleteAndRecord />
      </>,
    );
    await screen.findByText("a@b.com");

    await userEvent.click(screen.getByRole("button", { name: "delete" }));

    await waitFor(() => expect(answer).toBe("2026-12-13T12:00:00Z"));
    expect(signedInWhenLeaving).toBe(true);
    await waitFor(() => expect(getCsrfToken()).toBeNull());
    expect(seen).toEqual([{ password: "password123" }]);
  });

  it("restore signs the account in, as login does", async () => {
    server.use(http.post(`${env.apiBaseUrl}/auth/restore`, () => HttpResponse.json(AUTHED_USER)));
    function RestoreButton() {
      const { restore } = useAuth();
      return <button onClick={() => restore("alice@example.com", "password123")}>restore</button>;
    }
    renderWithProviders(
      <>
        <ProbeUser />
        <RestoreButton />
      </>,
    );
    await screen.findByText("anon");

    await userEvent.click(screen.getByRole("button", { name: "restore" }));

    await screen.findByText("alice@example.com");
    expect(getCsrfToken()).toBe("tok-abc");
  });
});
