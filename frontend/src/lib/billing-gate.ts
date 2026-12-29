import type { RouterContextProvider } from "react-router";
import { getSignupPolicy } from "@/api/public";
import { cloudflareContext } from "@/lib/load-context";
import { busyOnOverload } from "@/lib/overload";
import { ssrOriginHeaders } from "@/lib/ssr-origin";

/** Throws a 404 while the subscription is not on sale (SB-16). Both `/subscribe` loaders start
 *  with it. A policy that could not be read is an error, never a 404. */
export async function requireBillingEnabled({
  request,
  context,
}: {
  request: Request;
  context: Readonly<RouterContextProvider>;
}): Promise<void> {
  const { env } = context.get(cloudflareContext);
  const policy = await busyOnOverload(() =>
    getSignupPolicy(env.API_BASE_URL, { headers: ssrOriginHeaders(env, request) }),
  );
  if (!policy.billing_enabled) {
    throw new Response(null, { status: 404, statusText: "Page not found" });
  }
}
