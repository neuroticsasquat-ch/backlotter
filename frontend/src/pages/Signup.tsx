import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ApiError } from "@/api/client";
import { useSignupPolicy } from "@/api/signup-policy";
import { useAuth } from "@/components/AuthContext";
import { Turnstile } from "@/components/Turnstile";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { WaitlistForm } from "@/components/waitlist/WaitlistForm";
import { detailOf, retryHint } from "@/lib/api-errors";
import { safeNext, withNext } from "@/lib/safe-next";
import { SITE_NAME } from "@/lib/seo";

/**
 * Shown both when the widget reports itself unavailable and when a submit is attempted while
 * it still is. One string, because the second case must not silently downgrade to "complete
 * the check below" and point at a widget that was never rendered.
 */
const WIDGET_UNAVAILABLE_MESSAGE =
  "The bot check couldn't load, so signup can't continue. Disable any ad blocker for this page and reload.";

export function Signup() {
  const { user, known, signup } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  // Where the visitor was (FT-19): the verification link brings them back to it.
  const next = safeNext(params.get("next"));
  const policy = useSignupPolicy();
  const [email, setEmail] = useState(() => params.get("email") ?? "");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState(() => params.get("invite") ?? "");
  // The API refused a signup for having no code: signup is invite-only whatever the policy said.
  const [inviteRefused, setInviteRefused] = useState(false);
  // Under invite-only signup (WL-18), whether the visitor has a code to bring to the account
  // form: arrived with `?invite=`, or entered one and pressed Continue. Until then the page
  // says invite-only instead of offering a form that would be refused.
  const [codeInHand, setCodeInHand] = useState(() => params.has("invite"));
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const [widgetUnavailable, setWidgetUnavailable] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // Bumped on every failed attempt to remount <Turnstile> — siteverify spends the token, so
  // a retry with the one already in hand would be refused as a replay.
  const [challenge, setChallenge] = useState(0);

  const inviteRequired = policy.data?.invite_required === true;
  // The invite field is for invite-only signup alone. Under open signup a code from a link is
  // neither shown nor sent: it gives nothing, and a spent one would refuse the signup. While the
  // policy is unknown, a link's code is the best sign of which it is.
  const askForCode = inviteRefused || (policy.data ? inviteRequired : params.has("invite"));

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    const code = askForCode ? inviteCode.trim() : "";
    if (password.length < 8) {
      setError("Password must be at least 8 characters.");
      return;
    }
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
      await signup({
        email,
        password,
        displayName,
        turnstileToken,
        inviteCode: code || undefined,
        next: next ?? undefined,
      });
      // Onboarding, not the feed (D-17). An account without a grant is not bounced back
      // from there — `/welcome` renders the locked state itself (D-41), which is what a new
      // signup needs to be told before it goes looking for a timeline. `next` goes along for the
      // verification banner there, whose re-sent link has to carry it too.
      navigate(withNext("/welcome", next));
      return;
    } catch (err) {
      if (err instanceof ApiError) {
        const detail = detailOf(err);
        if (err.status === 403 && detail === "invalid_invite") {
          // With SIGNUP_OPEN off the API raises this for a caller who supplied no code at
          // all, so the message has to ask for one rather than blame one they never typed.
          if (code) {
            setError("That invite code is invalid, already used, or doesn't match this email.");
          } else {
            setError("Signups are invite-only right now. Enter the invite code you were sent.");
            setInviteRefused(true);
          }
        } else if (err.status === 403) {
          setError("That bot check didn't go through. Please try it again.");
        } else if (err.status === 409) {
          setError("This email is already registered.");
        } else if (err.status === 422) {
          setError("Please check your input and try again.");
        } else if (err.status === 429) {
          setError(
            `Too many signup attempts from your network. Please try again ${retryHint(err)}.`,
          );
        } else if (err.status === 503) {
          setError("Signups are briefly unavailable. Please try again in a few minutes.");
        } else {
          setError("Something went wrong. Please try again.");
        }
      } else {
        setError("Something went wrong. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
    // Only reached on failure — the happy path returned above and is navigating away.
    setTurnstileToken(null);
    setWidgetUnavailable(false);
    setChallenge((n) => n + 1);
  }

  // Unknown policy falls back to today's page (WL-17): a neutral wait while it loads, then the
  // open form if the read failed, where the `403 invalid_invite` handling is the backstop.
  if (policy.isPending) {
    return (
      <div className="mx-auto max-w-sm py-12">
        <p role="status" className="text-muted-foreground">
          Loading…
        </p>
      </div>
    );
  }

  if (inviteRequired && !codeInHand) {
    return (
      <InviteOnly
        billingEnabled={policy.data?.billing_enabled === true}
        // This page does not turn a signed-in reader away, and one with access needs no offer.
        offerSubscribe={known && !user?.entitled}
        waitlistOpen={policy.data?.waitlist_open === true}
        next={next}
        code={inviteCode}
        onCodeChange={setInviteCode}
        onContinue={() => {
          setInviteCode((code) => code.trim());
          setCodeInHand(true);
        }}
      />
    );
  }

  // What a free account is (FT-21, FT-28). The limit is the API's to say, so that sentence waits
  // for a policy that was read.
  const freeFollowLimit = policy.data?.free_follow_limit;

  return (
    <div className="mx-auto max-w-sm py-12">
      <h1 className="text-2xl font-semibold mb-2">Create your {SITE_NAME} account</h1>
      <p className="mb-6 text-sm text-muted-foreground">
        {freeFollowLimit !== undefined &&
          `A free account follows up to ${freeFollowLimit} films, people, studios or franchises, with your own feed and a weekly digest. `}
        Backlotter covers US release dates, and the subscription is sold in the US only.
      </p>
      <form onSubmit={onSubmit} className="space-y-4">
        <div>
          <label htmlFor="email" className="block text-sm">
            Email
          </label>
          <Input
            id="email"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            aria-describedby="email-help"
            className="mt-1"
          />
          <p id="email-help" className="text-xs text-gray-500 mt-1">
            Your email won't be shown to other users.
          </p>
        </div>
        <div>
          <label htmlFor="display_name" className="block text-sm">
            Username
          </label>
          <Input
            id="display_name"
            type="text"
            required
            maxLength={100}
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            aria-describedby="display-name-help"
            className="mt-1"
          />
          <p id="display-name-help" className="text-xs text-gray-500 mt-1">
            This is the name other users will see on the site.
          </p>
        </div>
        <div>
          <label htmlFor="password" className="block text-sm">
            Password
          </label>
          <Input
            id="password"
            type="password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="mt-1"
          />
          <p className="text-xs text-gray-500 mt-1">At least 8 characters.</p>
        </div>
        {askForCode && (
          // The code is what lets this form through (WL-18), so it is a visible, required field
          // rather than something behind a disclosure.
          <div>
            <label htmlFor="invite_code" className="block text-sm">
              Invite code
            </label>
            <Input
              id="invite_code"
              type="text"
              required
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value)}
              aria-describedby="invite-code-help"
              className="mt-1"
              autoComplete="off"
            />
            <p id="invite-code-help" className="text-xs text-gray-500 mt-1">
              The code you were sent with your invite.
            </p>
          </div>
        )}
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
          {submitting ? "Creating account…" : "Sign up"}
        </button>
      </form>
      <p className="mt-4 text-sm">
        Already have an account?{" "}
        <Link to={withNext("/login", next)} className="underline">
          Log in
        </Link>
      </p>
    </div>
  );
}

export default Signup;

/**
 * `/signup` under invite-only signup before the visitor has a code (WL-18, "no code yet"): the
 * page says so up front instead of letting them fill in the account form and pass the bot
 * check only to be refused. Once billing is on it offers the subscription instead, which brings
 * an account with it (SB-6, SB-15), and the invite form stays as it is.
 *
 * Continue carries the code to the account form without calling the API. The code is checked
 * when that form is submitted, as it always was: `invite_service.redeem` answers unknown, used
 * and wrong-address codes with one error on purpose, and a pre-check would weaken that.
 */
function InviteOnly({
  billingEnabled,
  offerSubscribe,
  waitlistOpen,
  next,
  code,
  onCodeChange,
  onContinue,
}: {
  /** Known to be on: the page speaks of the subscription and not of the waitlist (SB-15). */
  billingEnabled: boolean;
  /** The reader is known not to be entitled already. Asked only while billing is on. */
  offerSubscribe: boolean;
  /** Known to be open: the policy read succeeded and said so (WL-17). */
  waitlistOpen: boolean;
  /** The checked return address, for the link to sign in. */
  next: string | null;
  code: string;
  onCodeChange: (code: string) => void;
  onContinue: () => void;
}) {
  const [open, setOpen] = useState(false);

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (code.trim()) onContinue();
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      {billingEnabled ? (
        <>
          <h1 className="text-2xl font-semibold mb-6">Subscribe to {SITE_NAME}</h1>
          <p className="text-sm">
            An account comes with the subscription, so there is no separate signup.
          </p>
          {offerSubscribe && (
            <Button asChild className="mt-6 w-full">
              <Link to="/subscribe">Subscribe</Link>
            </Button>
          )}
        </>
      ) : (
        <>
          <h1 className="text-2xl font-semibold mb-6">{SITE_NAME} is invite-only right now</h1>
          <p className="text-sm">
            New accounts need an invite code while we build the subscription.
          </p>
          {waitlistOpen && (
            <section aria-labelledby="waitlist-heading" className="mt-6">
              <h2 id="waitlist-heading" className="text-sm font-medium mb-3">
                Get one email when subscriptions open.
              </h2>
              <WaitlistForm />
            </section>
          )}
        </>
      )}
      <div className="mt-6">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls="invite-code-entry"
          className="text-sm text-gray-600 underline"
        >
          Have an invite code?
        </button>
        {open && (
          <form id="invite-code-entry" onSubmit={onSubmit} className="mt-2 space-y-3">
            <div>
              <label htmlFor="invite_code" className="block text-sm">
                Invite code
              </label>
              <Input
                id="invite_code"
                type="text"
                required
                // `required` alone lets whitespace through, and Continue would then do nothing.
                pattern=".*\S.*"
                title="Enter the invite code you were sent."
                value={code}
                onChange={(e) => onCodeChange(e.target.value)}
                className="mt-1"
                autoComplete="off"
              />
            </div>
            <button type="submit" className="w-full rounded bg-black text-white py-2">
              Continue
            </button>
          </form>
        )}
      </div>
      <p className="mt-6 text-sm">
        Already have an account?{" "}
        <Link to={withNext("/login", next)} className="underline">
          Log in
        </Link>
      </p>
    </div>
  );
}
