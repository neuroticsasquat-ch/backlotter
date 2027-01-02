import { useId } from "react";

import { SubscribeOffer } from "@/components/subscribe/SubscribeOffer";

import { sectionClass, sectionHeadingClass } from "./styles";

/**
 * The calendar section of an account that is not entitled: the iCal feed is a **locked** feature
 * (FT-2), so this says what it is and ends with the offer. It shows no address, and the API sends
 * none. `CalendarSection` takes its place for an entitled account.
 *
 * The address is kept while the feed is locked (D-40), so a calendar subscribed to it earlier
 * fills again when the account is entitled again.
 */
export function LockedCalendarSection() {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className={`${sectionClass} bg-muted/40`}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Calendar
      </h3>
      <p className="mt-2 text-sm text-muted-foreground">
        A calendar feed is part of the subscription. It puts the US release dates of the films you
        follow in your own calendar app, and moves them when the dates do.
      </p>
      <p className="mt-2 text-sm text-muted-foreground">
        If you had a calendar link before, it is kept, and works again with the subscription.
      </p>
      <SubscribeOffer />
    </section>
  );
}
