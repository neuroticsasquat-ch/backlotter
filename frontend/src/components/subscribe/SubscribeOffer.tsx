import { Link } from "react-router";

import { useBillingEnabled } from "@/api/signup-policy";
import { Button } from "@/components/ui/button";
import { WaitlistControl } from "@/components/waitlist/WaitlistControl";

/**
 * What a locked feature offers an account that is not entitled (SB-15): *Subscribe* while the
 * subscription is on sale, and until then the waitlist control (WL-19).
 *
 * Placed in `LockedPanel` and `LockedDeliverySection`, which an entitled account never sees, so it
 * does not check the account itself.
 */
export function SubscribeOffer() {
  if (!useBillingEnabled()) return <WaitlistControl />;
  return (
    <div className="mt-4">
      <Button asChild size="sm">
        <Link to="/subscribe">Subscribe</Link>
      </Button>
    </div>
  );
}
