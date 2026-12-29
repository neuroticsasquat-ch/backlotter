import { useId } from "react";
import { Link } from "react-router";

import { usePortal } from "@/api/billing";
import { useBillingEnabled } from "@/api/signup-policy";
import type { AuthedUser, Subscription } from "@/api/types";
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
 * For every signed-in account, locked ones too: a subscriber who has lost access needs the
 * portal most. While the subscription is not on sale (SB-16) an account that has none sees
 * nothing, so this renders its group as well as its section.
 */
export function SubscriptionSection({ user }: { user: AuthedUser }) {
  const headingId = useId();
  const onSale = useBillingEnabled();
  const portal = usePortal();
  const { subscription } = user;
  if (!subscription && !onSale) return null;

  const canSubscribe = onSale && !isSubscriber(user);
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
        </div>
        {portal.error && (
          <p role="alert" className="mt-3 text-sm text-red-600">
            We couldn&apos;t open the page that manages your subscription. Try again in a moment.
          </p>
        )}
        <div className="mt-4 flex flex-wrap gap-3">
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
          {canSubscribe && (
            <Button asChild size="sm">
              <Link to="/subscribe">Subscribe</Link>
            </Button>
          )}
        </div>
      </section>
    </SettingsGroup>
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
