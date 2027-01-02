import { Link } from "react-router";

import { useBillingEnabled } from "@/api/signup-policy";
import { Button } from "@/components/ui/button";
import { WaitlistControl } from "@/components/waitlist/WaitlistControl";

/**
 * What an account that is not entitled is offered (SB-15, FT-26): *Subscribe* while the
 * subscription is on sale, and until then the waitlist control (WL-19).
 *
 * It does not check the account itself. Most of its places are ones an entitled account never
 * sees: the locked features, the at-limit prompt, and a free account's follows page and My feed
 * banner. The settings Subscription section is one it does see, and checks.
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
