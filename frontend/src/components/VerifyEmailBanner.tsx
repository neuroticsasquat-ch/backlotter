import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import { safeNext, withNext } from "@/lib/safe-next";
import { useAuth } from "./AuthContext";
import { useResendVerification } from "./use-resend-verification";

/** Dismissal lives in `sessionStorage`, not `localStorage`: the nudge should come back next
 *  time the user opens the site, but not once per navigation within a visit. */
const DISMISSED_KEY = "backlotter:verify-banner-dismissed";

function readDismissed(): boolean {
  try {
    return sessionStorage.getItem(DISMISSED_KEY) === "1";
  } catch {
    // Storage can be unavailable (private mode, blocked cookies). Showing the banner is the
    // safe failure: it is a nudge, and it stays dismissible for the life of the component.
    return false;
  }
}

function writeDismissed(): void {
  try {
    sessionStorage.setItem(DISMISSED_KEY, "1");
  } catch {
    // Ignore — the in-memory state below still hides the banner for this page view.
  }
}

/**
 * Nudges a signed-in user with an unconfirmed address to verify it.
 *
 * Renders nothing when signed out or already verified, which is what keeps it safe to mount
 * unconditionally in the SPA layout rather than threading it through each authed page.
 * Verification gates outbound mail (D-18) and following (FT-4), and the rest of the site works
 * without it, so this is worded as a prompt, not a warning, and it is dismissible. The follow
 * controls say what they need themselves (`ConfirmEmailPrompt`).
 *
 * On a page with a `?next=`, as `/welcome` has after a signup that carried one, the re-sent
 * link carries it too (FT-19).
 */
export function VerifyEmailBanner() {
  const { user } = useAuth();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const [dismissed, setDismissed] = useState(readDismissed);
  const { status, resend } = useResendVerification(next);

  if (!user || user.email_verified || dismissed) return null;

  return (
    <div
      role="status"
      className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900"
    >
      <div className="mx-auto flex max-w-5xl items-center gap-3">
        <p className="flex-1">
          {status === "sent" ? (
            <>Sent — check {user.email} for the confirmation link.</>
          ) : (
            <>
              Confirm your email address so we can send you your digest.{" "}
              <Link to={withNext("/verify", next)} className="underline">
                How this works
              </Link>
              {status === "failed" && (
                <span className="ml-2">Couldn't send just now — try again.</span>
              )}
            </>
          )}
        </p>
        {status !== "sent" && (
          <button
            type="button"
            onClick={() => void resend(user.email)}
            disabled={status === "sending"}
            className="underline disabled:opacity-50"
          >
            {status === "sending" ? "Sending…" : "Resend"}
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            writeDismissed();
            setDismissed(true);
          }}
          aria-label="Dismiss"
          className="px-1 text-amber-700 hover:text-amber-900"
        >
          ×
        </button>
      </div>
    </div>
  );
}

export default VerifyEmailBanner;
