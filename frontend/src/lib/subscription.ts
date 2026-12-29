import type { AuthedUser, SubscriptionPlan } from "@/api/types";

/** The backend's `TRIAL_DAYS` (`billing_service.py`), which is what Checkout is opened with. The
 *  two move together, or the page promises a trial Stripe does not give. */
export const TRIAL_DAYS = 14;

/** What each plan costs, before tax. The charge itself is a Stripe Price (SB-2), so changing a
 *  figure is a change in Stripe and one here. */
export const PLANS: readonly {
  id: SubscriptionPlan;
  name: string;
  price: string;
}[] = [
  { id: "monthly", name: "Monthly", price: "$4 a month" },
  { id: "annual", name: "Annual", price: "$40 a year" },
];

const DAY_MS = 24 * 60 * 60 * 1000;

/** The calendar date a trial started at `now` is first charged on (SB-25), as "January 11", in
 *  `timeZone` or else the browser's own. */
export function firstChargeDate(now: Date, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-US", { month: "long", day: "numeric", timeZone }).format(
    new Date(now.getTime() + TRIAL_DAYS * DAY_MS),
  );
}

/** Stripe's statuses for a subscription that has ended for good, the backend's
 *  `_TERMINAL_STATUSES`. In any other, Checkout answers `409 already_subscribed`. */
const ENDED_STATUSES = new Set(["canceled", "incomplete_expired"]);

/** Whether the account is a **subscriber** (CONTEXT.md): it has a subscription that has not
 *  ended. Not the same as `entitled`, which a comp gives too. */
export function isSubscriber(user: AuthedUser | null): boolean {
  return !!user?.subscription && !ENDED_STATUSES.has(user.subscription.status);
}

const DATE_FORMAT = { year: "numeric", month: "short", day: "numeric" } as const;

/** A date Stripe set, as "Jan 11, 2027", on the subscriber's own calendar like
 *  {@link firstChargeDate}: the UTC day `formatEventDate` gives is a day late for an evening
 *  renewal in the US. Browser-only unless `timeZone` is given. */
export function billingDate(iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat("en-US", { ...DATE_FORMAT, timeZone }).format(new Date(iso));
}
