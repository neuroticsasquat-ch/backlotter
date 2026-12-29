import { useId } from "react";
import { Link } from "react-router";

import { useBillingEnabled } from "@/api/signup-policy";
import { SubscribeOffer } from "@/components/subscribe/SubscribeOffer";

import { linkClass, sectionClass, sectionHeadingClass } from "./styles";

/**
 * What an account without a grant sees in place of the delivery block (D-41): the honest
 * state, not an empty one. The subscriber links go with it — for this account they would
 * only ever reach another locked panel.
 *
 * It does not say when access ended. It ends with the offer `LockedPanel` makes: Subscribe, or the waitlist
 * until billing is on (SB-15).
 */
export function LockedDeliverySection() {
  const headingId = useId();
  const onSale = useBillingEnabled();
  return (
    <section aria-labelledby={headingId} className={`${sectionClass} bg-muted/40`}>
      <h3 id={headingId} className={sectionHeadingClass}>
        {onSale ? "Delivery needs a subscription" : "Delivery is not open yet"}
      </h3>
      <p className="mt-2 text-sm text-muted-foreground">
        Digest emails and calendar subscriptions are part of the subscription, along with following
        films and people.
        {!onSale && " Access is limited while we build that tier, so there is nothing to buy yet."}
      </p>
      <p className="mt-2 text-sm text-muted-foreground">
        Anything you set up before is kept. If your access is restored, it all comes back exactly as
        you left it.
      </p>
      <SubscribeOffer />
      <p className="mt-4 text-sm">
        <Link to="/feed" className={linkClass}>
          Browse everything we track
        </Link>
      </p>
    </section>
  );
}
