import { useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { useAuth } from "@/components/AuthContext";
import type { AuthedUser } from "@/api/types";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/api/client";
import { useSignupPolicy } from "@/api/signup-policy";
import { pendingDeletionDate } from "@/lib/account-deletion";
import { formatEventDate } from "@/lib/format";
import { safeNext, withNext } from "@/lib/safe-next";
import { SITE_NAME } from "@/lib/seo";

/** What the settings page's Delete account hands this page in router state (AM-20). */
type LoginLocationState = { purgeAfter?: string } | null;

export function Login() {
  const { user, known, login, restore } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  // Only a policy known to be invite-only changes the signup line; loading or failed keeps
  // today's (WL-17), so a failed read never hides the way in.
  const policy = useSignupPolicy().data;
  const inviteRequired = policy?.invite_required === true;
  const waitlistOpen = policy?.waitlist_open === true;
  const billingEnabled = policy?.billing_enabled === true;
  // This page does not turn a signed-in reader away, and one with access needs no offer, so
  // Subscribe waits until the account is known.
  const offerSubscribe = billingEnabled && known && !user?.entitled;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  // The purge date of an account the right password just reached, while the restore panel is
  // up (AM-21). Component state only: a reload drops it, with the credentials, back to the form.
  const [pendingUntil, setPendingUntil] = useState<string | null>(null);
  const deletionRequestedUntil = (location.state as LoginLocationState)?.purgeAfter ?? null;

  function signedIn(user: AuthedUser) {
    // An explicit `next` is where the visitor was headed before the guard stopped them, and
    // always wins — including over the onboarding landing below. One that leaves the site is no
    // `next` at all (FT-19).
    navigate(next ?? landingFor(user));
  }

  function failed(err: unknown) {
    if (err instanceof ApiError && err.status === 401) {
      setError("Email or password is incorrect.");
    } else {
      setError("Something went wrong. Please try again.");
    }
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      signedIn(await login(email, password));
    } catch (err) {
      const purgeAfter = pendingDeletionDate(err);
      if (purgeAfter) setPendingUntil(purgeAfter);
      else failed(err);
    } finally {
      setSubmitting(false);
    }
  }

  async function onRestore() {
    setError(null);
    setSubmitting(true);
    try {
      const user = await restore(email, password);
      // A toast rather than a line on the page it lands on: the landing may be either layout,
      // and both mount a Toaster that shows a toast raised before it mounted.
      toast.success("Your account is restored. It will not be deleted.");
      signedIn(user);
    } catch (err) {
      // The password was right a moment ago; a 401 now is a lockout or a change made
      // elsewhere. Either way the form is where to try again.
      setPendingUntil(null);
      failed(err);
    } finally {
      setSubmitting(false);
    }
  }

  function onNotNow() {
    setPendingUntil(null);
    setEmail("");
    setPassword("");
  }

  if (pendingUntil) {
    return (
      <div className="mx-auto max-w-sm py-12">
        <h1 className="text-2xl font-semibold mb-6">Restore your account?</h1>
        <p className="text-sm">
          This account is scheduled for deletion on {formatEventDate(pendingUntil)}. Restore it?
        </p>
        <div className="mt-6 space-y-3">
          <button
            type="button"
            onClick={onRestore}
            disabled={submitting}
            className="w-full rounded bg-black text-white py-2 disabled:opacity-50"
          >
            {submitting ? "Restoring…" : "Restore account"}
          </button>
          <button
            type="button"
            onClick={onNotNow}
            disabled={submitting}
            className="w-full rounded border border-border py-2 disabled:opacity-50"
          >
            Not now
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      <h1 className="text-2xl font-semibold mb-6">Log in to {SITE_NAME}</h1>
      {deletionRequestedUntil && (
        <p role="status" className="mb-6 text-sm">
          Your account is scheduled for deletion on {formatEventDate(deletionRequestedUntil)}. Sign
          in before then to keep it.
        </p>
      )}
      <form onSubmit={onSubmit} className="space-y-4">
        <div>
          <label htmlFor="email" className="block text-sm">
            Email
          </label>
          <Input
            id="email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className="mt-1"
          />
        </div>
        <div>
          <label htmlFor="password" className="block text-sm">
            Password
          </label>
          <Input
            id="password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            className="mt-1"
          />
        </div>
        {error && <p className="text-sm text-red-600">{error}</p>}
        <button
          type="submit"
          disabled={submitting}
          className="w-full rounded bg-black text-white py-2 disabled:opacity-50"
        >
          {submitting ? "Logging in…" : "Log in"}
        </button>
      </form>
      <p className="mt-4 text-sm">
        <Link to="/forgot" className="underline">
          Forgot your password?
        </Link>
      </p>
      {/* The signup line (WL-18): for a visitor without an invite, Subscribe once billing is on
          (SB-15) or else the waitlist while there is one to join, then the way in for one who
          has an invite. Open signup offers neither: Subscribe replaces it (SB-7), so the two are
          never on together. */}
      {inviteRequired ? (
        <>
          {offerSubscribe && (
            <p className="mt-2 text-sm">
              New here?{" "}
              <Link to="/subscribe" className="underline">
                Subscribe
              </Link>
            </p>
          )}
          {!billingEnabled && waitlistOpen && (
            <p className="mt-2 text-sm">
              New here? {SITE_NAME} is invite-only right now.{" "}
              <Link to="/waitlist" className="underline">
                Join the waitlist
              </Link>
            </p>
          )}
          <p className="mt-2 text-sm">
            Have an invite?{" "}
            <Link to={withNext("/signup", next)} className="underline">
              Create your account
            </Link>
          </p>
        </>
      ) : (
        <p className="mt-2 text-sm">
          New here?{" "}
          <Link to={withNext("/signup", next)} className="underline">
            Sign up
          </Link>
        </p>
      )}
    </div>
  );
}

export default Login;

/**
 * Where a sign-in with no `next` lands (IO-10).
 *
 * `/welcome` while the account is entitled and has not reached the last step there:
 * access given after signup arrives silently, so the first sign-in after it is the only moment the app
 * gets to say "you can set this up now" (NEU-1358). Reaching the last step marks the account
 * (IO-12), so the steps are offered until they are finished and never after — whatever the
 * account follows, which is why this reads the sign-in reply and fetches nothing.
 *
 * Home for everyone else: a free account has its feed there, and `/welcome` would offer it a
 * locked import first.
 */
function landingFor(user: AuthedUser): string {
  return user.entitled && !user.onboarded ? "/welcome" : "/";
}
