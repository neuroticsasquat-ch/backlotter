import { apiFetch } from "./client";

/** Join the waitlist as a visitor (WL-9). No session and no CSRF. `204` whatever the address:
 *  new, already on the list, or held by an account, so the answer says nothing about which.
 *  `403 waitlist_closed` with `WAITLIST_OPEN` off, checked before the token is spent;
 *  `403 invalid_turnstile` and `503 turnstile_unavailable` as signup gives them; `429` on the
 *  `waitlist` bucket. */
export const joinWaitlist = (body: { email: string; turnstile_token: string }) =>
  apiFetch<void>("/waitlist", { method: "POST", body: JSON.stringify(body) });
