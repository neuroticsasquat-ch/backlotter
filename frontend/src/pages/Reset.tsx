import { useState } from "react";
import { Link, useSearchParams } from "react-router";

import * as authApi from "@/api/auth";
import { useAuth } from "@/components/AuthContext";
import { NewPasswordForm } from "@/components/NewPasswordForm";

/**
 * Land the `/reset?token=` link from the reset mail and set a new password.
 *
 * `POST /auth/reset` spends the token, sets the password and drops every session the account
 * has — including, potentially, this browser's. It deliberately does not sign the caller in,
 * so the only honest ending here is "now log in".
 */
export function Reset() {
  const [params] = useSearchParams();
  const { refresh } = useAuth();
  const token = params.get("token") ?? "";
  const [done, setDone] = useState(false);

  async function onSubmit(password: string) {
    await authApi.resetPassword({ token, new_password: password });
    setDone(true);
    // The backend drops *every* session for the account, this browser's included. Without
    // this the cached `["me"]` (60s) and the in-memory CSRF token would keep the header and
    // the verify banner showing a signed-in user whose next request 401s for no visible
    // reason. Re-reading `/me` is also the safe move in the case the backend's own docstring
    // worries about — a reset link opened in a browser signed in as somebody else.
    await refresh();
  }

  if (!token) {
    return (
      <div className="mx-auto max-w-sm py-12">
        <h1 className="text-2xl font-semibold mb-4">That link is incomplete</h1>
        <p className="text-sm">
          This page needs the reset link from your email. Open the link again, or{" "}
          <Link to="/forgot" className="underline">
            ask for a new one
          </Link>
          .
        </p>
      </div>
    );
  }

  if (done) {
    return (
      <div className="mx-auto max-w-sm py-12">
        <h1 className="text-2xl font-semibold mb-4">Password updated</h1>
        <p className="text-sm">
          Your new password is set. For safety we signed you out on every device, including this
          one, so log in again to continue.
        </p>
        <p className="mt-4 text-sm">
          <Link to="/login" className="underline">
            Log in
          </Link>
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-sm py-12">
      <h1 className="text-2xl font-semibold mb-6">Set a new password</h1>
      <NewPasswordForm
        onSubmit={onSubmit}
        submitLabel="Set new password"
        deadLinkMessage="That reset link is invalid or has expired. Ask for a new one."
      />
      <p className="mt-4 text-sm">
        <Link to="/forgot" className="underline">
          Request a new reset link
        </Link>
      </p>
    </div>
  );
}

export default Reset;
