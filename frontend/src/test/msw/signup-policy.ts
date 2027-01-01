import { HttpResponse, http } from "msw";
import { env } from "@/env";
import type { SignupPolicy } from "@/api/types";

const url = `${env.apiBaseUrl}/auth/signup-policy`;

/** `GET /auth/signup-policy` answering with `policy`. The default is open signup — the page
 *  every test written before the policy existed was written against. Billing
 *  is off, as it is on every deployment until launch (SB-16). */
export const signupPolicyHandler = (policy: Partial<SignupPolicy> = {}) =>
  http.get(url, () =>
    HttpResponse.json<SignupPolicy>({
      invite_required: false,
      waitlist_open: true,
      billing_enabled: false,
      free_follow_limit: 5,
      ...policy,
    }),
  );

/** The policy under invite-only signup (SIGNUP_OPEN off). */
export const inviteOnlyPolicy = () => signupPolicyHandler({ invite_required: true });

/** The policy from launch day on (SB-16): the subscription is on sale, and accounts still come
 *  only from an invite or a purchase (SB-7). The waitlist stays open here, as it does until the
 *  launch runbook closes it, so a test sees *Subscribe* take its place. */
export const billingOnPolicy = () =>
  signupPolicyHandler({ invite_required: true, billing_enabled: true });

/** The policy read failing, which every reader treats as "render today's page". */
export const signupPolicyFails = () =>
  http.get(url, () => HttpResponse.json({ detail: "internal_error" }, { status: 500 }));
