import type { RouterContextProvider } from "react-router";
import { getSignupPolicy } from "@/api/public";
import type { SignupPolicy } from "@/api/types";
import { cloudflareContext } from "@/lib/load-context";
import { busyOnOverload } from "@/lib/overload";
import { ssrOriginHeaders } from "@/lib/ssr-origin";

/** Throws a 404 while the subscription is not on sale (SB-16), and otherwise answers the policy it
 *  read. Both `/subscribe` loaders start with it. A policy that could not be read is an error,
 *  never a 404. */
export async function requireBillingEnabled({
  request,
  context,
}: {
  request: Request;
  context: Readonly<RouterContextProvider>;
}): Promise<SignupPolicy> {
  const { env } = context.get(cloudflareContext);
  const policy = await busyOnOverload(() =>
    getSignupPolicy(env.API_BASE_URL, { headers: ssrOriginHeaders(env, request) }),
  );
  if (!policy.billing_enabled) {
    throw new Response(null, { status: 404, statusText: "Page not found" });
  }
  return policy;
}
