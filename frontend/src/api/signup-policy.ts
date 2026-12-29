import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type { SignupPolicy } from "./types";

/** The one key the signup policy is cached under (WL-17). */
export const signupPolicyKey = ["signup-policy"] as const;

export const fetchSignupPolicy = () => apiFetch<SignupPolicy>("/auth/signup-policy");

/**
 * The API's signup policy (WL-17), the only browser reader of it; the `/subscribe` loaders read
 * it through `getSignupPolicy`. Like `["me"]` it must never
 * resolve during a server render: the client-only SPA subtree calls it, and so do the public
 * header's menus (WL-19, SB-15), whose first client paint is the server's — no policy, so no
 * waitlist or Subscribe row — because the query only ever runs in the browser. A locked follow
 * button reads it too, and is never in a server render, having an account.
 *
 * `retry: false` because every reader has a fallback: while the policy is unknown — loading
 * or failed — each renders what it rendered before the policy existed, so a failed read never
 * hides the way in. Five minutes stale because the switches behind it change by redeploy.
 * `refetchOnMount: true` restates the library default on purpose: the header's
 * `accountQueryClient` defaults every query to `"always"` for `["me"]`'s sake, which would
 * refetch the policy each time the account popover opens.
 */
export function useSignupPolicy() {
  return useQuery({
    queryKey: signupPolicyKey,
    queryFn: fetchSignupPolicy,
    staleTime: 5 * 60 * 1000,
    refetchOnMount: true,
    retry: false,
  });
}

/**
 * Whether the subscription is known to be on sale (SB-16), which is when every slot that offered
 * the waitlist, or said access could not be bought, offers *Subscribe* instead (SB-15). False while
 * the policy is loading or failed, as for every reader above.
 *
 * It says nothing about the reader: a slot that an entitled account can see checks that itself.
 */
export function useBillingEnabled(): boolean {
  return useSignupPolicy().data?.billing_enabled === true;
}
