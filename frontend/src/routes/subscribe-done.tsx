/* eslint-disable react-refresh/only-export-components -- route files intentionally export loader + meta + ErrorBoundary alongside the component */
import { useEffect, useState } from "react";
import { Link } from "react-router";
import type { Route } from "./+types/subscribe-done";
import { useAuth } from "@/components/AuthContext";
import { SubscribeErrorBoundary } from "@/components/subscribe/SubscribeErrorBoundary";
import { requireBillingEnabled } from "@/lib/billing-gate";
import { busyHeaders } from "@/lib/overload";
import { buildMeta } from "@/lib/seo";

export async function loader({ request, context }: Route.LoaderArgs) {
  await requireBillingEnabled({ request, context });
  return null;
}

export function headers(args: Route.HeadersArgs) {
  return busyHeaders(args);
}

export function meta({ error, location }: Route.MetaArgs): Route.MetaDescriptors {
  return [
    ...buildMeta({
      title: error ? "Page not found" : "Subscribe",
      pathname: location.pathname,
    }),
    { name: "robots", content: "noindex" },
  ];
}

const POLL_INTERVAL_MS = 2_000;
const GIVE_UP_AFTER_MS = 30_000;

/**
 * Re-reads the account until it is entitled or known to be signed out, for 30 seconds. Answers
 * whether that time ran out. A read that failed is neither, so it is asked again.
 *
 * Each read is scheduled when the last one ends, not on an interval: `refresh` drops a read
 * still in flight, so on a slow connection an interval would never let one finish.
 */
function useWaitForAccess(): boolean {
  const { user, known, refresh } = useAuth();
  const [gaveUp, setGaveUp] = useState(false);
  const settled = known && (user === null || user.entitled);
  const waiting = !settled && !gaveUp;

  useEffect(() => {
    if (!waiting) return;
    let stopped = false;
    let next: ReturnType<typeof setTimeout>;
    const schedule = () => {
      next = setTimeout(async () => {
        await refresh();
        if (!stopped) schedule();
      }, POLL_INTERVAL_MS);
    };
    schedule();
    const deadline = setTimeout(() => setGaveUp(true), GIVE_UP_AFTER_MS);
    return () => {
      stopped = true;
      clearTimeout(next);
      clearTimeout(deadline);
    };
  }, [waiting, refresh]);

  return gaveUp;
}

/**
 * `/subscribe/done` (SB-15): where Stripe Checkout returns a buyer. The webhook that gives them
 * access can land after they do, so this says only what it can see (project spec §7): access
 * once `/me` reports it, and to a signed-out buyer, that a mail is coming.
 */
export default function SubscribeDonePage() {
  const { user, known, resolving } = useAuth();
  const gaveUp = useWaitForAccess();

  // A null account is only the signed-out answer once a read has given it and none is in flight:
  // one cached before a sign-in elsewhere on the site is being replaced.
  if (known && !user && !resolving) {
    return (
      <Panel heading="Check your email">
        <p>
          We&apos;re writing to the address you gave at checkout. For a new account, the email has a
          link to set a password. If you already have one, you can{" "}
          <Link to="/login" className="underline underline-offset-4 hover:text-foreground">
            log in
          </Link>
          . If we couldn&apos;t accept the purchase, the email says why.
        </p>
        <GetHelp />
      </Panel>
    );
  }
  if (user?.entitled) {
    return (
      <Panel heading="You're in">
        <p role="status">Your account has access to everything in the subscription.</p>
        <p className="mt-4">
          {/* A full load, because the header keeps its own copy of the account and would go on
              showing the menu of one without access. */}
          <Link to="/" reloadDocument className="underline underline-offset-4">
            Go to My feed
          </Link>
        </p>
      </Panel>
    );
  }
  return (
    <Panel heading="Thank you">
      <p role="status">
        {gaveUp
          ? "Your payment is still being confirmed. Check back in a few minutes, and check your email: if we couldn't accept the purchase, it says why."
          : user
            ? "We're confirming your payment…"
            : "Loading…"}
      </p>
      {gaveUp && <GetHelp />}
    </Panel>
  );
}

function GetHelp() {
  return (
    <p className="mt-4">
      Nothing arrived, or something looks wrong?{" "}
      <Link to="/support" className="underline underline-offset-4 hover:text-foreground">
        Get help
      </Link>
      .
    </p>
  );
}

function Panel({ heading, children }: { heading: string; children: React.ReactNode }) {
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 text-center">
      <h1 className="text-2xl font-semibold">{heading}</h1>
      <div className="mt-4 text-sm text-muted-foreground">{children}</div>
    </div>
  );
}

export function ErrorBoundary({ error }: { error: unknown }) {
  return <SubscribeErrorBoundary error={error} />;
}
