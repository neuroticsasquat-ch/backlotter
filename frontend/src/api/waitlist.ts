import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "./client";
import { waitlistKey } from "./query-keys";
import type { WaitlistMembership } from "./types";

/** Join the waitlist as a visitor (WL-9). No session and no CSRF. `204` whatever the address:
 *  new, already on the list, or held by an account, so the answer says nothing about which.
 *  `403 waitlist_closed` with `WAITLIST_OPEN` off, checked before the token is spent;
 *  `403 invalid_turnstile` and `503 turnstile_unavailable` as signup gives them; `429` on the
 *  `waitlist` bucket. */
export const joinWaitlist = (body: { email: string; turnstile_token: string }) =>
  apiFetch<void>("/waitlist", { method: "POST", body: JSON.stringify(body) });

/** The signed-in account's own membership (WL-12). Open to every account, entitled or not. */
export const fetchMyWaitlist = () => apiFetch<WaitlistMembership>("/me/waitlist");

/** Join as the account (WL-12). Idempotent: a second call answers the first `joined_at`.
 *  `403 waitlist_closed` with `WAITLIST_OPEN` off. */
export const joinMyWaitlist = () => apiFetch<WaitlistMembership>("/me/waitlist", { method: "PUT" });

/** Leave (WL-12). `204` whether or not the account was on the list, and whether or not the
 *  waitlist is still open: leaving is never refused. */
export const leaveMyWaitlist = () => apiFetch<void>("/me/waitlist", { method: "DELETE" });

/** The membership under `waitlistKey`. `enabled` because only a signed-in account has one;
 *  the caller says whether there is an account to ask about. */
export function useMyWaitlist(enabled: boolean) {
  return useQuery({ queryKey: waitlistKey, queryFn: fetchMyWaitlist, enabled });
}

/** Join, and write the answer into `waitlistKey`, so every control on the page agrees without
 *  a refetch (WL-19). A read in flight is cancelled first so it cannot land over the answer. */
export function useJoinMyWaitlist() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: joinMyWaitlist,
    onSuccess: async (membership) => {
      await qc.cancelQueries({ queryKey: waitlistKey });
      qc.setQueryData(waitlistKey, membership);
    },
  });
}

/** Leave, and write "not on the list" into `waitlistKey`, as {@link useJoinMyWaitlist}. */
export function useLeaveMyWaitlist() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: leaveMyWaitlist,
    onSuccess: async () => {
      await qc.cancelQueries({ queryKey: waitlistKey });
      qc.setQueryData<WaitlistMembership>(waitlistKey, { joined_at: null });
    },
  });
}
