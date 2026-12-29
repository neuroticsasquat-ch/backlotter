import { useState } from "react";

import { ApiError } from "@/api/client";
import { Input } from "@/components/ui/input";

/** Mirror `PasswordResetConsumeRequest.new_password` on the backend; a mailed link must not
 *  be the weakest of the ways a password gets set, and a passphrase over the cap should
 *  be caught here rather than come back as an opaque 422. */
const MIN_PASSWORD_LENGTH = 8;
const MAX_PASSWORD_LENGTH = 128;

/**
 * The password form behind a mailed link: `/reset` and `/set-password`.
 *
 * `onSubmit` spends the link's token with the password, and does whatever follows. What it
 * throws is explained here, a 400 being the one that means the link itself is dead.
 */
export function NewPasswordForm({
  onSubmit,
  submitLabel,
  deadLinkMessage,
}: {
  onSubmit: (password: string) => Promise<void>;
  submitLabel: string;
  deadLinkMessage: string;
}) {
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters.`);
      return;
    }
    if (password.length > MAX_PASSWORD_LENGTH) {
      setError(`Password must be at most ${MAX_PASSWORD_LENGTH} characters.`);
      return;
    }
    if (password !== confirm) {
      setError("The two passwords don't match.");
      return;
    }
    setSubmitting(true);
    try {
      await onSubmit(password);
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        setError(deadLinkMessage);
      } else if (err instanceof ApiError && err.status === 422) {
        setError("Please check your input and try again.");
      } else {
        setError("Something went wrong. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div>
        <label htmlFor="password" className="block text-sm">
          New password
        </label>
        <Input
          id="password"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
          minLength={MIN_PASSWORD_LENGTH}
          maxLength={MAX_PASSWORD_LENGTH}
          autoComplete="new-password"
          className="mt-1"
        />
        <p className="text-xs text-gray-500 mt-1">At least {MIN_PASSWORD_LENGTH} characters.</p>
      </div>
      <div>
        <label htmlFor="confirm_password" className="block text-sm">
          Confirm new password
        </label>
        <Input
          id="confirm_password"
          type="password"
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          required
          autoComplete="new-password"
          className="mt-1"
        />
      </div>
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
        {submitting ? "Saving…" : submitLabel}
      </button>
    </form>
  );
}
