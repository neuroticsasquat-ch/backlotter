/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta + ErrorBoundary alongside the component */
import { useSyncExternalStore, type ReactNode } from "react";
import { Link } from "react-router";
import type { Route } from "./+types/subscribe";
import { useCheckout } from "@/api/billing";
import { ApiError } from "@/api/client";
import { useAuth } from "@/components/AuthContext";
import { useFollowAccess } from "@/components/follow/access";
import { ConfirmEmailPanel } from "@/components/follow/ConfirmEmail";
import { SubscribeErrorBoundary } from "@/components/subscribe/SubscribeErrorBoundary";
import { Button } from "@/components/ui/button";
import { detailOf, retryHint } from "@/lib/api-errors";
import { requireBillingEnabled } from "@/lib/billing-gate";
import { busyHeaders } from "@/lib/overload";
import { withNext } from "@/lib/safe-next";
import { buildMeta, SITE_NAME } from "@/lib/seo";
import { firstChargeDate, isSubscriber, PLANS, TRIAL_DAYS } from "@/lib/subscription";

export async function loader({ request, context }: Route.LoaderArgs) {
  const policy = await requireBillingEnabled({ request, context });
  return {
    // The server's clock, so hydration renders the date the server did.
    now: new Date().toISOString(),
    freeFollowLimit: policy.free_follow_limit,
  };
}

export function headers(args: Route.HeadersArgs) {
  return busyHeaders(args);
}

export function meta({ loaderData, location }: Route.MetaArgs): Route.MetaDescriptors {
  if (!loaderData) {
    return [
      ...buildMeta({ title: "Page not found", pathname: location.pathname }),
      { name: "robots", content: "noindex" },
    ];
  }
  return buildMeta({
    title: "Subscribe",
    description: `Follow the films and people you care about. ${PLANS.map((plan) => plan.price).join(" or ")}, with a ${TRIAL_DAYS}-day free trial. US only.`,
    pathname: location.pathname,
  });
}

/** The first of the fifty states' calendars to be behind: a date in it is never later than the
 *  buyer's own, so the server's guess can only name too early a day to cancel by. */
const SERVER_TIME_ZONE = "Pacific/Honolulu";

const neverChanges = () => () => {};

/** The date of the first charge on the buyer's own calendar. The server cannot know which that
 *  is, so its render and hydration use {@link SERVER_TIME_ZONE}, and the browser's date replaces
 *  it as the buttons start to work. */
function useFirstChargeDate(serverNow: string): string {
  return useSyncExternalStore(
    neverChanges,
    () => firstChargeDate(new Date()),
    () => firstChargeDate(new Date(serverNow), SERVER_TIME_ZONE),
  );
}

/** Where a visitor's plan button goes: a subscription is bought by an account (FT-13), and the
 *  verification link brings the new one back here. */
const SIGN_UP_TO_SUBSCRIBE = withNext("/signup", "/subscribe");

/**
 * `/subscribe` (SB-15, FT-27): the free account beside the subscription, with both plans and
 * what they cost. Public, and read by visitors, who are sent to make an account from either
 * column. Only a signed-in account with a verified address gets the buttons that open Checkout.
 *
 * Until the account is known the page is the visitor's, which is what the server renders. When
 * it could not be read there is nothing to press, since a subscriber would otherwise be sent to
 * make a second account.
 */
export default function SubscribePage({ loaderData }: Route.ComponentProps) {
  const { user, known, resolving } = useAuth();
  const access = useFollowAccess();
  const checkout = useCheckout();
  const chargeDate = useFirstChargeDate(loaderData.now);

  if (isSubscriber(user) || isAlreadySubscribed(checkout.error)) return <AlreadySubscribed />;

  const trial = !user?.subscription;
  const unreadable = !known && !resolving;
  const visitor = !user && !unreadable;
  return (
    <div className="mx-auto max-w-4xl px-4 py-8">
      <h1 className="text-2xl font-semibold">Subscribe to {SITE_NAME}</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Reading the site is free. With an account you can follow films, people, studios and
        franchises.
      </p>

      <div className="mt-6 grid items-start gap-4 sm:grid-cols-2">
        <Column
          id="free"
          name="Free"
          features={[
            `${loaderData.freeFollowLimit} follows`,
            "Your own feed and calendar",
            "A weekly digest",
          ]}
        >
          {visitor && (
            <Button asChild size="tap" variant="outline" className="mt-6 w-full">
              <Link to="/signup">Start free</Link>
            </Button>
          )}
          {access === "free" && (
            <p className="mt-6 text-sm text-muted-foreground">Your current account</p>
          )}
        </Column>

        <Column
          id="subscription"
          name="Subscription"
          features={[
            "Unlimited follows",
            "A daily or weekly digest",
            "Import your Letterboxd or TMDB watchlist",
            "A calendar feed for your calendar app",
          ]}
        >
          {PLANS.map((plan) => (
            <section
              key={plan.id}
              aria-labelledby={`plan-${plan.id}`}
              className="mt-6 border-t border-border pt-4"
            >
              <h3 id={`plan-${plan.id}`} className="font-semibold">
                {plan.name}
              </h3>
              <p className="mt-1 text-xl font-semibold">{plan.price}</p>
              <p className="mt-2 text-sm text-muted-foreground">
                {trial
                  ? `Free until ${chargeDate}, then ${plan.price}.`
                  : `${plan.price}, charged today.`}
              </p>
              {visitor && (
                <Button asChild size="tap" className="mt-4 w-full">
                  <Link to={SIGN_UP_TO_SUBSCRIBE}>Choose {plan.name.toLowerCase()}</Link>
                </Button>
              )}
              {!visitor && access !== "unverified" && (
                <Button
                  size="tap"
                  className="mt-4 w-full"
                  disabled={unreadable || resolving || checkout.isPending}
                  onClick={() => checkout.mutate(plan.id)}
                >
                  {checkout.isPending && checkout.variables === plan.id
                    ? "Opening checkout…"
                    : `Choose ${plan.name.toLowerCase()}`}
                </Button>
              )}
            </section>
          ))}

          {access === "unverified" && (
            <div className="mt-6">
              <ConfirmEmailPanel headingLevel="h3" purpose="subscribe" />
            </div>
          )}
          {unreadable && (
            <p role="alert" className="mt-4 text-sm text-destructive">
              We couldn&apos;t check your account. Reload the page to try again.
            </p>
          )}
          {checkout.error && (
            <p role="alert" className="mt-4 text-sm text-destructive">
              {checkoutErrorMessage(checkout.error)}
            </p>
          )}

          <p className="mt-4 text-sm text-muted-foreground">
            By subscribing you agree to our{" "}
            <Link to="/terms" className="underline underline-offset-4 hover:text-foreground">
              Terms of Service
            </Link>{" "}
            and{" "}
            <Link to="/privacy" className="underline underline-offset-4 hover:text-foreground">
              Privacy Policy
            </Link>
            .
          </p>

          <ul className="mt-6 space-y-2 text-sm text-muted-foreground">
            {trial && (
              <li>
                Starts with a {TRIAL_DAYS}-day free trial. We take your card first. Cancel before{" "}
                {chargeDate} and you are charged nothing.
              </li>
            )}
            <li>
              Renews every month or every year until you cancel. Cancel any time and keep access to
              the end of what you paid for.
            </li>
            <li>US only: checkout needs a US billing address. Sales tax may be added there.</li>
            {visitor && (
              <li>
                You make a free account first. Once your email is confirmed, you come back here to
                subscribe.
              </li>
            )}
            {!user && (
              <li>
                Subscribed before?{" "}
                <Link
                  to={withNext("/login", "/subscribe")}
                  className="underline underline-offset-4 hover:text-foreground"
                >
                  Sign in
                </Link>{" "}
                first. Each account gets one free trial.
              </li>
            )}
          </ul>
        </Column>
      </div>

      <p className="mt-6 text-sm text-muted-foreground">
        Questions before you buy? See{" "}
        <Link to="/support" className="underline underline-offset-4 hover:text-foreground">
          Support
        </Link>
        .
      </p>
    </div>
  );
}

/** One side of the comparison: what it is called, what it gives, and then how to get it. */
function Column({
  id,
  name,
  features,
  children,
}: {
  id: string;
  name: string;
  features: readonly string[];
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="rounded-lg border border-border p-6">
      <h2 id={id} className="text-lg font-semibold">
        {name}
      </h2>
      <ul className="mt-4 list-disc space-y-1 pl-5 text-sm">
        {features.map((feature) => (
          <li key={feature}>{feature}</li>
        ))}
      </ul>
      {children}
    </section>
  );
}

function AlreadySubscribed() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">You&apos;re subscribed</h1>
      <p className="mt-6 text-sm">
        <Link to="/me/settings" className="underline underline-offset-4 hover:text-foreground">
          Go to your settings
        </Link>
      </p>
    </div>
  );
}

function isAlreadySubscribed(error: Error | null): boolean {
  return error instanceof ApiError && detailOf(error) === "already_subscribed";
}

function checkoutErrorMessage(error: Error): string {
  if (error instanceof ApiError && error.status === 429) {
    return `That's a lot of tries. Try again ${retryHint(error)}.`;
  }
  return "We couldn't open checkout. You have not been charged. Try again in a moment.";
}

export function ErrorBoundary({ error }: { error: unknown }) {
  return <SubscribeErrorBoundary error={error} />;
}
