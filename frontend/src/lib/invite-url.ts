import type { Invite } from "@/api/types";

export type InviteLinkFields = Pick<Invite, "code" | "email_hint">;

/**
 * The signup link an admin hands out for one invite (NEU-1408, D-1408.4).
 *
 * `Signup.tsx` already reads `?invite=` (under invite-only signup, opens the account form with the
 * code filled in; under open signup, ignored) and `?email=` (prefills the address), so the link
 * is that page on this site's origin with both set — the email only when the code is hinted,
 * since an unhinted code is spendable by anyone.
 *
 * The origin is a parameter rather than `window.location.origin` read here, so the helper is
 * testable without a DOM; each caller passes the page's own origin. Values go through
 * `URLSearchParams`, so a `+` in an address survives the round trip instead of arriving as a
 * space.
 *
 * Only the code and hint are read, so `/admin/waitlist` can build the link from an entry's
 * `outstanding_invite_code` and address without a whole `Invite` (WL-21).
 */
export function inviteSignupUrl(invite: InviteLinkFields, origin: string): string {
  const params = new URLSearchParams({ invite: invite.code });
  if (invite.email_hint !== null) params.set("email", invite.email_hint);
  return `${origin.replace(/\/$/, "")}/signup?${params}`;
}
