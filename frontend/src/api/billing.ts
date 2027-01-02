import { useMutation } from "@tanstack/react-query";
import { apiFetch } from "./client";
import type { SubscriptionPlan } from "./types";

/** Open a Checkout session for a plan and get the URL to send the browser to. For a signed-in
 *  account with a verified address (FT-13): 401 signed out, 403 `verification_required`
 *  unverified. 409 `already_subscribed` for an account whose subscription has not ended, 429 on
 *  the `checkout` bucket, 503 `stripe_unavailable` when Stripe fails. */
export const openCheckout = (plan: SubscriptionPlan) =>
  apiFetch<{ url: string }>("/billing/checkout", {
    method: "POST",
    body: JSON.stringify({ plan }),
  });

/** {@link openCheckout}, leaving the site for the URL it answers. */
export function useCheckout() {
  return useMutation({
    mutationFn: openCheckout,
    onSuccess: ({ url }) => window.location.assign(url),
  });
}

/** Open a Customer Portal session, where the card, the plan and cancelling are (SB-14), and get
 *  the URL to send the browser to. For any account that has ever had a subscription, with access
 *  or without. 404 `billing_disabled` while the subscription is not on sale, 503
 *  `stripe_unavailable` when Stripe fails. */
export const openPortal = () => apiFetch<{ url: string }>("/me/billing/portal", { method: "POST" });

/** {@link openPortal}, leaving the site for the URL it answers. */
export function usePortal() {
  return useMutation({
    mutationFn: openPortal,
    onSuccess: ({ url }) => window.location.assign(url),
  });
}
