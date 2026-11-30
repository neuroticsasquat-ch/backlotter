import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import * as authApi from "@/api/auth";
import { setCsrfToken } from "@/api/client";
import { sessionsKey } from "@/api/query-keys";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { accountChangeMessage } from "./account-change-message";
import { sectionClass, sectionHeadingClass } from "./styles";

/** Mirror `PasswordChangeRequest.new_password` on the backend, as `/reset` mirrors its own
 *  request model: the three ways a password gets set share one policy. */
const MIN_PASSWORD_LENGTH = 8;
const MAX_PASSWORD_LENGTH = 128;

/**
 * Set a new password against the current one. The backend rotates the session as it does so
 * and answers with a fresh CSRF token, which has to be installed here — otherwise the next
 * mutation from this tab fails its CSRF check with a password that just changed successfully.
 */
export function ChangePasswordForm() {
  const qc = useQueryClient();
  const headingId = useId();
  const currentId = useId();
  const newId = useId();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setChanged(false);
    setSubmitting(true);
    try {
      const user = await authApi.changePassword({ current_password: current, new_password: next });
      setCsrfToken(user.csrf_token);
      qc.setQueryData(["me"], user);
      // The change ends every session the account had and opens this one afresh, so the
      // sessions list below now names sessions that no longer exist.
      void qc.invalidateQueries({ queryKey: sessionsKey });
      setChanged(true);
      setCurrent("");
      setNext("");
    } catch (err) {
      setError(accountChangeMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={onSubmit} aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Change your password
      </h3>

      {changed && (
        <p role="status" className="mt-3 text-sm text-foreground">
          Password changed.
        </p>
      )}

      <div className="mt-4 space-y-4">
        <div>
          <Label htmlFor={currentId}>Current password</Label>
          <Input
            id={currentId}
            type="password"
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            required
            autoComplete="current-password"
            className="mt-1"
          />
        </div>
        <div>
          <Label htmlFor={newId}>New password</Label>
          <Input
            id={newId}
            type="password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            required
            minLength={MIN_PASSWORD_LENGTH}
            maxLength={MAX_PASSWORD_LENGTH}
            autoComplete="new-password"
            className="mt-1"
          />
          <p className="mt-1 text-xs text-muted-foreground">
            At least {MIN_PASSWORD_LENGTH} characters.
          </p>
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <Button type="submit" variant="outline" disabled={submitting}>
          {submitting ? "Changing…" : "Change password"}
        </Button>
      </div>
    </form>
  );
}
