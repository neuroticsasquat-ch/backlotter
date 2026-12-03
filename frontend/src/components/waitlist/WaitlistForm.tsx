import { useState } from "react";
import { Link } from "react-router";

import { ApiError } from "@/api/client";
import { joinWaitlist } from "@/api/waitlist";
import { Turnstile } from "@/components/Turnstile";
import { Input } from "@/components/ui/input";
import { detailOf, retryHint } from "@/lib/api-errors";

/** As on signup: shown when the widget reports itself unavailable and when a submit is tried
 *  while it still is, so the second case never points at a widget that was never rendered. */
const WIDGET_UNAVAILABLE_MESSAGE =
  "The bot check couldn't load, so you can't join the waitlist. Disable any ad blocker for this page and reload.";

function messageFor(err: unknown): string {
  if (!(err instanceof ApiError)) return "Something went wrong. Please try again.";
  if (err.status === 403 && detailOf(err) === "waitlist_closed") return "The waitlist is closed.";
  if (err.status === 403) return "That bot check didn't go through. Please try it again.";
  if (err.status === 422) return "Please check your email address and try again.";
  if (err.status === 429) {
    return `Too many attempts from your network. Please try again ${retryHint(err)}.`;
  }
  if (err.status === 503) {
    return "The waitlist is briefly unavailable. Please try again in a few minutes.";
  }
  return "Something went wrong. Please try again.";
}

/**
 * The one visitor waitlist form (WL-19), on `/signup` while invite-only and on `/waitlist`.
 *
 * The API answers `204` for every address it accepts — new, already listed, or held by an
 * account (WL-9) — so success is one sentence and never says which. Errors follow
 * `Signup.tsx`, and a failed submit remounts the widget, because siteverify spends the token.
 */
export function WaitlistForm() {
  const [email, setEmail] = useState("");
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const [widgetUnavailable, setWidgetUnavailable] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [joined, setJoined] = useState(false);
  // Bumped on every failed attempt to remount <Turnstile>; see `Signup.tsx`.
  const [challenge, setChallenge] = useState(0);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!turnstileToken) {
      setError(
        widgetUnavailable
          ? WIDGET_UNAVAILABLE_MESSAGE
          : "Please complete the “I'm not a robot” check below.",
      );
      return;
    }
    setSubmitting(true);
    try {
      await joinWaitlist({ email, turnstile_token: turnstileToken });
      setJoined(true);
      return;
    } catch (err) {
      setError(messageFor(err));
    } finally {
      setSubmitting(false);
    }
    // Only reached on failure: the happy path returned above.
    setTurnstileToken(null);
    setWidgetUnavailable(false);
    setChallenge((n) => n + 1);
  }

  if (joined) {
    return (
      <p role="status" className="text-sm">
        You're on the list. We'll email you once, when subscriptions open.
      </p>
    );
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      <div>
        <label htmlFor="waitlist_email" className="block text-sm">
          Email
        </label>
        <Input
          id="waitlist_email"
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          autoComplete="email"
          className="mt-1"
        />
      </div>
      <Turnstile
        key={challenge}
        onToken={setTurnstileToken}
        onUnavailable={() => {
          setWidgetUnavailable(true);
          setError(WIDGET_UNAVAILABLE_MESSAGE);
        }}
      />
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={submitting}
        className="w-full rounded bg-black text-white py-2 disabled:opacity-50"
      >
        {submitting ? "Joining…" : "Join the waitlist"}
      </button>
      <p className="text-xs text-gray-500">
        We'll send you one email when subscriptions open, and nothing else. See our{" "}
        <Link to="/privacy" className="underline">
          Privacy Policy
        </Link>
        .
      </p>
    </form>
  );
}

export default WaitlistForm;
