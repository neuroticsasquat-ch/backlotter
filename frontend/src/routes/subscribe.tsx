/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta + ErrorBoundary alongside the component */
import { useSyncExternalStore } from "react";
import { Link } from "react-router";
import type { Route } from "./+types/subscribe";
import { useCheckout } from "@/api/billing";
import { ApiError } from "@/api/client";
import { useAuth } from "@/components/AuthContext";
import { SubscribeErrorBoundary } from "@/components/subscribe/SubscribeErrorBoundary";
import { Button } from "@/components/ui/button";
import { detailOf, retryHint } from "@/lib/api-errors";
import { requireBillingEnabled } from "@/lib/billing-gate";
import { busyHeaders } from "@/lib/overload";
import { buildMeta, SITE_NAME } from "@/lib/seo";
import { firstChargeDate, isSubscriber, PLANS, TRIAL_DAYS } from "@/lib/subscription";

export async function loader({ request, context }: Route.LoaderArgs) {
  await requireBillingEnabled({ request, context });
  // The server's clock, so hydration renders the date the server did.
  return { now: new Date().toISOString() };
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

/**
 * `/subscribe` (SB-15): what the subscription gives, what it costs, and a button per plan that
 * goes to Stripe Checkout. Public, and sold to a visitor with no account (SB-6).
 *
 * The buttons wait for the account to be known. Until then a subscriber would be offered a
 * second subscription, and an account that has used its trial (SB-4) would be promised another.
 * So they stay off when the account could not be read.
 */
export default function SubscribePage({ loaderData }: Route.ComponentProps) {
  const { user, known, resolving } = useAuth();
  const checkout = useCheckout();
  const chargeDate = useFirstChargeDate(loaderData.now);

  if (isSubscriber(user) || isAlreadySubscribed(checkout.error)) return <AlreadySubscribed />;

  const trial = !user?.subscription;
  return (
    <div className="mx-auto max-w-3xl px-4 py-8">
      <h1 className="text-2xl font-semibold">Subscribe to {SITE_NAME}</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        Reading the site is free. A subscription makes it yours:
      </p>
      <ul className="mt-4 list-disc space-y-1 pl-5 text-sm">
        <li>Follow films, people, studios and franchises.</li>
        <li>My feed: only the updates about what you follow.</li>
        <li>A daily or weekly email with what changed.</li>
        <li>Release dates for your films in your own calendar app.</li>
        <li>Import your watchlist from Letterboxd or TMDB.</li>
      </ul>

      <div className="mt-6 grid gap-4 sm:grid-cols-2">
        {PLANS.map((plan) => (
          <section
            key={plan.id}
            aria-labelledby={`plan-${plan.id}`}
            className="rounded-lg border border-border p-6"
          >
            <h2 id={`plan-${plan.id}`} className="text-lg font-semibold">
              {plan.name}
            </h2>
            <p className="mt-1 text-xl font-semibold">{plan.price}</p>
            <p className="mt-2 text-sm text-muted-foreground">
              {trial
                ? `Free until ${chargeDate}, then ${plan.price}.`
                : `${plan.price}, charged today.`}
            </p>
            <Button
              size="tap"
              className="mt-4 w-full"
              disabled={!known || resolving || checkout.isPending}
              onClick={() => checkout.mutate(plan.id)}
            >
              {checkout.isPending && checkout.variables === plan.id
                ? "Opening checkout…"
                : `Choose ${plan.name.toLowerCase()}`}
            </Button>
          </section>
        ))}
      </div>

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

      {!known && !resolving && (
        <p role="alert" className="mt-4 text-sm text-destructive">
          We couldn&apos;t check your account. Reload the page to try again.
        </p>
      )}
      {checkout.error && (
        <p role="alert" className="mt-4 text-sm text-destructive">
          {checkoutErrorMessage(checkout.error)}
        </p>
      )}

      <ul className="mt-6 space-y-2 text-sm text-muted-foreground">
        {trial && (
          <li>
            Starts with a {TRIAL_DAYS}-day free trial. We take your card first. Cancel before{" "}
            {chargeDate} and you are charged nothing.
          </li>
        )}
        <li>
          Renews every month or every year until you cancel. Cancel any time and keep access to the
          end of what you paid for.
        </li>
        <li>US only: checkout needs a US billing address. Sales tax may be added there.</li>
        {!user && (
          <>
            <li>You don&apos;t need an account first. We email you a link to set a password.</li>
            <li>
              Subscribed before?{" "}
              <Link
                to="/login?next=%2Fsubscribe"
                className="underline underline-offset-4 hover:text-foreground"
              >
                Sign in
              </Link>{" "}
              first. Each account gets one free trial.
            </li>
          </>
        )}
      </ul>
      <p className="mt-4 text-sm text-muted-foreground">
        Questions before you buy? See{" "}
        <Link to="/support" className="underline underline-offset-4 hover:text-foreground">
          Support
        </Link>
        .
      </p>
    </div>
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
