import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type { SignupPolicy } from "./types";

/** The one key the signup policy is cached under (WL-17). */
export const signupPolicyKey = ["signup-policy"] as const;

export const fetchSignupPolicy = () => apiFetch<SignupPolicy>("/auth/signup-policy");

/**
 * The API's signup policy (WL-17), the only frontend reader of it. Like `["me"]` it must never
 * resolve during a server render, so only the client-only SPA subtree calls it.
 *
 * `retry: false` because every reader has a fallback: while the policy is unknown — loading
 * or failed — each renders what it rendered before the policy existed, so a failed read never
 * hides the way in. Five minutes stale because the switches behind it change by redeploy.
 */
export function useSignupPolicy() {
  return useQuery({
    queryKey: signupPolicyKey,
    queryFn: fetchSignupPolicy,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });
}
