import { useState } from "react";

import { ApiError } from "@/api/client";
import { useSignupPolicy } from "@/api/signup-policy";
import { useJoinMyWaitlist, useLeaveMyWaitlist, useMyWaitlist } from "@/api/waitlist";
import { useAuth } from "@/components/AuthContext";
import { Button } from "@/components/ui/button";
import { detailOf } from "@/lib/api-errors";

function messageFor(err: unknown): string {
  if (err instanceof ApiError && err.status === 403 && detailOf(err) === "waitlist_closed") {
    return "The waitlist is closed.";
  }
  return "Something went wrong. Please try again.";
}

/**
 * The account's own waitlist control (WL-19): a signed-in account joins or leaves in one
 * click, with no password and no confirm dialog, because each button is undone by the other.
 *
 * - not joined, and the policy says the waitlist is open: "Tell me when subscriptions open";
 * - joined: the sentence naming the address the email goes to, and "Take me off", whether or
 *   not the waitlist is still open — leaving is never refused (WL-12);
 * - not joined, and the waitlist closed or the policy unknown: nothing;
 * - while the membership read is in flight, or if it failed: nothing.
 *
 * Placed on `/waitlist`, and in `LockedPanel` and `LockedDeliverySection` until billing is on
 * (`SubscribeOffer`, SB-15). The membership lives under `waitlistKey` and a successful write
 * lands there, so every placement agrees.
 */
export function WaitlistControl() {
  const { user } = useAuth();
  const membership = useMyWaitlist(user !== null);
  const policy = useSignupPolicy();
  const join = useJoinMyWaitlist();
  const leave = useLeaveMyWaitlist();
  const [error, setError] = useState<string | null>(null);

  if (!user || !membership.data) return null;
  const joined = membership.data.joined_at !== null;
  if (!joined && policy.data?.waitlist_open !== true) return null;

  const busy = join.isPending || leave.isPending;
  const handlers = {
    onSuccess: () => setError(null),
    onError: (e: unknown) => setError(messageFor(e)),
  };

  return (
    <div className="mt-4 text-sm" aria-live="polite">
      {joined && <p>You're on the list. We'll email {user.email} once, when subscriptions open.</p>}
      <div className={`flex flex-wrap items-center gap-3 ${joined ? "mt-2" : ""}`}>
        {joined ? (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => leave.mutate(undefined, handlers)}
          >
            Take me off
          </Button>
        ) : (
          <Button size="sm" disabled={busy} onClick={() => join.mutate(undefined, handlers)}>
            Tell me when subscriptions open
          </Button>
        )}
        {error && (
          <p role="alert" className="text-red-600">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

export default WaitlistControl;
