import { useState } from "react";

import { useFreeFollowLimit } from "@/components/follow/FollowLimit";
import { SubscribeOffer } from "@/components/subscribe/SubscribeOffer";

/** Dismissal lives in this browser and nowhere else (FT-25), and for good: unlike the
 *  verification banner's, it does not come back with the next visit. */
const DISMISSED_KEY = "backlotter:free-account-banner-dismissed";

function readDismissed(): boolean {
  // The server has no storage to read. It never shows the banner either, because the account
  // never resolves there.
  if (typeof window === "undefined") return false;
  try {
    return localStorage.getItem(DISMISSED_KEY) === "1";
  } catch {
    // Storage can be unavailable (private mode, blocked cookies). Showing the banner is the safe
    // failure: it can still be dismissed for as long as the page is open.
    return false;
  }
}

function writeDismissed(): void {
  try {
    localStorage.setItem(DISMISSED_KEY, "1");
  } catch {
    // Ignore: the state below still hides the banner for this page view.
  }
}

/**
 * What a **free account** has and what the subscription adds, above its My feed (FT-25). Only a
 * free account sees it: nobody else has a follow limit.
 */
export function FreeAccountBanner() {
  const limit = useFreeFollowLimit();
  const [dismissed, setDismissed] = useState(readDismissed);
  if (limit === null || dismissed) return null;

  return (
    <section
      aria-label="Your free account"
      className="mt-4 rounded-lg border border-border bg-muted/30 p-4"
    >
      <div className="flex items-start gap-3">
        <p className="flex-1 text-sm text-foreground">
          You are on a free account: {limit} follows and a weekly digest. A subscription adds
          unlimited follows, a daily digest, imports and a calendar feed.
        </p>
        <button
          type="button"
          onClick={() => {
            writeDismissed();
            setDismissed(true);
          }}
          aria-label="Dismiss"
          className="-mr-2 -mt-2 flex size-11 shrink-0 items-center justify-center text-muted-foreground transition-colors hover:text-foreground md:size-9"
        >
          ×
        </button>
      </div>
      <SubscribeOffer />
    </section>
  );
}
