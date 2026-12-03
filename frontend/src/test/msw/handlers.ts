import { HttpResponse, http } from "msw";
import { env } from "@/env";
import { entityEventsDefaults } from "./entity-events";
import { makeSession } from "./sessions";
import { signupPolicyHandler } from "./signup-policy";

const base = env.apiBaseUrl;

export const handlers = [
  // Default: unauthenticated — individual tests can override with server.use(...)
  http.get(`${base}/me`, () => HttpResponse.json({ detail: "auth_required" }, { status: 401 })),

  // Verification and password reset (NEU-1342). The happy path is the default because the
  // interesting cases — an expired token, a transport failure — are per-test overrides; all
  // four routes answer with an empty body, 202 for a request and 204 for a spent token.
  http.post(`${base}/auth/verify/request`, () => new HttpResponse(null, { status: 202 })),
  http.post(`${base}/auth/verify`, () => new HttpResponse(null, { status: 204 })),
  http.post(`${base}/auth/reset/request`, () => new HttpResponse(null, { status: 202 })),
  http.post(`${base}/auth/reset`, () => new HttpResponse(null, { status: 204 })),

  // The signup policy (WL-17), open: `/signup` and `/login` read it on every mount, and open
  // signup is the page the tests that are not about invite-only were written against.
  // `test/msw/signup-policy.ts` builds the invite-only and failing cases.
  signupPolicyHandler(),

  // The settings page's account changes (NEU-1382). Same reasoning: the refusals — a wrong
  // password, an address already taken — are what a test overrides to see.
  http.post(`${base}/auth/email-change/request`, () => new HttpResponse(null, { status: 202 })),
  http.post(`${base}/auth/email-change/confirm`, () => new HttpResponse(null, { status: 204 })),

  // The entity pages' Recent activity section (EF-18), empty. Every person, studio and
  // franchise page fetches its cards in the loader now, so a default keeps the tests that are
  // about the rest of those pages from having to stub a stream they never assert on.
  ...entityEventsDefaults,

  // No open import (NEU-1452). `/welcome` and the timeline both ask on every entitled mount, so
  // the 204 is the default and the open cases are per-test overrides (`activeImportHandler`).
  http.get(`${base}/me/import/active`, () => new HttpResponse(null, { status: 204 })),

  // The settings page's session list (AM-9): only the caller's own, so the page tests that are
  // about its other sections need not stub it. `test/msw/sessions.ts` builds the others.
  http.get(`${base}/me/sessions`, () => HttpResponse.json({ items: [makeSession()] })),

  // Not on the waitlist (WL-12): every locked panel and the locked settings section mount the
  // waitlist control, which asks. `test/msw/waitlist.ts` builds the joined and failing cases.
  http.get(`${base}/me/waitlist`, () => HttpResponse.json({ joined_at: null })),
];

/** The 400 both consume routes answer with for a token that is unknown, spent, or expired. */
export const invalidTokenResponse = () =>
  HttpResponse.json({ detail: "invalid_token" }, { status: 400 });

/** The 401 the password-checked account routes answer with for the wrong current password. */
export const invalidCredentialsResponse = () =>
  HttpResponse.json({ detail: "invalid_credentials" }, { status: 401 });

/** The 409 both email-change routes answer with for an address another account holds. */
export const emailInUseResponse = () =>
  HttpResponse.json({ detail: "email_in_use" }, { status: 409 });
