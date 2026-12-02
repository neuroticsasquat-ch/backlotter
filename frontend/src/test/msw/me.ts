import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { AuthedUser } from "@/api/types";

type AccountOpts = {
  is_admin?: boolean;
  id?: string;
  email?: string;
  email_verified?: boolean;
  entitled?: boolean;
  onboarded?: boolean;
};

/** An account as every authed response carries it. Verified by default: an unconfirmed
 *  address is the exceptional state, and defaulting it the other way would put the
 *  verification banner on every authed test. `entitled` defaults the other way, to false — a
 *  closed-by-default grant (D-37) is the normal state of an account, so a test that wants
 *  access has to say so. `onboarded` defaults to false too, as a new account starts (IO-7). */
export function makeAuthedUser(opts: AccountOpts = {}): AuthedUser {
  return {
    id: opts.id ?? "u1",
    email: opts.email ?? "a@b.com",
    display_name: "Test User",
    is_admin: opts.is_admin ?? false,
    email_verified: opts.email_verified ?? true,
    entitled: opts.entitled ?? false,
    onboarded: opts.onboarded ?? false,
    created_at: new Date().toISOString(),
    csrf_token: "test-csrf",
  };
}

/** A `/me` handler returning an authenticated user; toggle the flags per test
 *  ({@link makeAuthedUser} has the defaults). */
export function meHandler(opts: AccountOpts = {}) {
  return http.get(`${env.apiBaseUrl}/me`, () => HttpResponse.json(makeAuthedUser(opts)));
}

export function unauthMeHandler() {
  return http.get(`${env.apiBaseUrl}/me`, () =>
    HttpResponse.json({ detail: "auth_required" }, { status: 401 }),
  );
}

/** `POST /me/onboarding/complete` (IO-8), counting its calls and the CSRF header each carried,
 *  since the route refuses one without it. Answers the account marked, or
 *  with `status` when given, so a test can see the last step survive a failure. Only an
 *  entitled account can reach the call, so the reply is entitled unless the test says not. */
export function onboardingCompleteHandler(opts: AccountOpts & { status?: number } = {}) {
  const calls = { count: 0, csrf: [] as (string | null)[] };
  const handler = http.post(`${env.apiBaseUrl}/me/onboarding/complete`, ({ request }) => {
    calls.count += 1;
    calls.csrf.push(request.headers.get("X-CSRF-Token"));
    if (opts.status) return HttpResponse.json({ detail: "boom" }, { status: opts.status });
    return HttpResponse.json(makeAuthedUser({ entitled: true, ...opts, onboarded: true }));
  });
  return { handler, calls };
}
