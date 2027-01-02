import { useId } from "react";

import { usePortal } from "@/api/billing";
import { useFollows } from "@/api/me";
import { useBillingEnabled } from "@/api/signup-policy";
import type { AuthedUser, Subscription } from "@/api/types";
import { useFreeFollowLimit } from "@/components/follow/FollowLimit";
import { SubscribeOffer } from "@/components/subscribe/SubscribeOffer";
import { Button } from "@/components/ui/button";
import { formatEventDate } from "@/lib/format";
import { billingDate, isSubscriber, PLANS } from "@/lib/subscription";

import { SettingsGroup } from "./SettingsGroup";
import { sectionClass, sectionHeadingClass } from "./styles";

/**
 * The account's subscription (SB-14): the plan, the one date that matters, and *Manage
 * subscription*, which goes to Stripe's Customer Portal. Changing the card, the plan or cancelling
 * all happen there. Without a subscription, or with one that has ended, it offers *Subscribe*.
 *
 * A **free account** is told so, with its follows counted against the limit (FT-25), and is offered
 * the waitlist while the subscription is not on sale (SB-16). Until then any other account with no
 * subscription sees nothing, so this renders its group as well as its section.
 */
export function SubscriptionSection({ user }: { user: AuthedUser }) {
  const headingId = useId();
  const onSale = useBillingEnabled();
  const portal = usePortal();
  const freeLimit = useFreeFollowLimit();
  const { subscription } = user;
  if (!subscription && !onSale && freeLimit === null) return null;

  // An entitled account can be here with no live subscription, on a comp. It is offered one to
  // buy, never the waitlist.
  const canSubscribe = (onSale || freeLimit !== null) && !isSubscriber(user);
  return (
    <SettingsGroup title="Subscription">
      <section aria-labelledby={headingId} className={sectionClass}>
        <h3 id={headingId} className={sectionHeadingClass}>
          Subscription
        </h3>
        <div className="mt-2 space-y-1 text-sm text-muted-foreground">
          {subscription ? (
            <SubscriptionState user={user} subscription={subscription} />
          ) : (
            <AccessUntil user={user} />
          )}
          {freeLimit !== null && <FreeAccountLine limit={freeLimit} />}
        </div>
        {portal.error && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            We couldn&apos;t open the page that manages your subscription. Try again in a moment.
          </p>
        )}
        {/* The offer spaces itself from a paragraph above it; beside a button it must not. */}
        <div className="mt-4 flex flex-wrap gap-3 *:mt-0">
          {subscription && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={portal.isPending}
              onClick={() => portal.mutate()}
            >
              {portal.isPending ? "Opening…" : "Manage subscription"}
            </Button>
          )}
          {canSubscribe && <SubscribeOffer />}
        </div>
      </section>
    </SettingsGroup>
  );
}

/** Every follow counts, a dormant one too, as it does against the limit (FT-3). Until the list has
 *  been read, or if it cannot be, the line says what the account is without the count. Read again
 *  on every visit, as the follows page does, for a follow made on a film page a moment ago. */
function FreeAccountLine({ limit }: { limit: number }) {
  const follows = useFollows({ refetchOnMount: "always" }).data?.items;
  return (
    <p>{follows ? `Free account: ${follows.length} of ${limit} follows.` : "Free account."}</p>
  );
}

function SubscriptionState({
  user,
  subscription,
}: {
  user: AuthedUser;
  subscription: Subscription;
}) {
  const plan = PLANS.find(({ id }) => id === subscription.plan)!;
  const sentence = liveSentence(subscription, plan.price);
  if (sentence !== null) {
    return (
      <>
        <p className="font-medium text-foreground">{plan.name} plan</p>
        <p>{sentence}</p>
      </>
    );
  }
  return (
    <>
      <p>
        {isSubscriber(user) ? "Your subscription is not active." : "Your subscription has ended."}
      </p>
      <AccessUntil user={user} />
    </>
  );
}

/** What a subscription that gives access says about itself, or null for one that does not. A
 *  cancelled trial is one that ends, not one with a charge to come. */
function liveSentence(subscription: Subscription, price: string): string | null {
  const { status, current_period_end, cancel_at_period_end, trial_end, grace_until } = subscription;
  if (status === "past_due") {
    return grace_until
      ? `Payment failed. We're retrying until ${billingDate(grace_until)}.`
      : "Payment failed. We're retrying.";
  }
  if (status !== "trialing" && status !== "active") return null;
  if (cancel_at_period_end) return `Ends ${billingDate(current_period_end)}`;
  if (status === "active") return `Renews ${billingDate(current_period_end)}`;
  return `Trial ends ${billingDate(trial_end ?? current_period_end)}, then ${price}`;
}

/** The end of an access no live subscription gives, so a **comp**'s. In UTC, which is how an admin
 *  picks the day (`toExpiryInstant`). */
function AccessUntil({ user }: { user: AuthedUser }) {
  if (!user.entitled || !user.entitled_until) return null;
  return <p>Access until {formatEventDate(user.entitled_until)}</p>;
}
