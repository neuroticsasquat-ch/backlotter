import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { accountQueryClient } from "@/components/layout/HeaderAccount";
import { accountChangeMessage } from "./account-change-message";
import { sectionClass, sectionHeadingClass } from "./styles";

/** Mirror the backend's `DisplayName` type (`app/dto.py`), which signup shares. */
const MAX_DISPLAY_NAME_LENGTH = 100;

/**
 * Change the display name against the current password (NEU-2597, AM-4). A name is not a
 * credential, but every other edit on this page asks for the password and the page has one
 * rule. The answer is the account as `/me` gives it, so it goes straight into the `["me"]`
 * query — twice, because the header is not on this page's cache: `HeaderAccount` is an island
 * with its own `accountQueryClient`, and writing only the page's would leave the old name in
 * the header until a reload. The session is not rotated, so unlike the password change there
 * is no CSRF token to install.
 */
export function DisplayNameForm({ currentName }: { currentName: string }) {
  const qc = useQueryClient();
  const headingId = useId();
  const nameId = useId();
  const passwordId = useId();
  const [name, setName] = useState(currentName);
  const [password, setPassword] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSaved(false);
    setSubmitting(true);
    try {
      const user = await authApi.changeDisplayName({
        display_name: name,
        current_password: password,
      });
      qc.setQueryData(["me"], user);
      accountQueryClient.setQueryData(["me"], user);
      setName(user.display_name);
      setSaved(true);
      setPassword("");
    } catch (err) {
      setError(displayNameMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={onSubmit} aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Display name
      </h3>

      {saved && (
        <p role="status" className="mt-3 text-sm text-foreground">
          Name saved.
        </p>
      )}

      <div className="mt-4 space-y-4">
        <div>
          <Label htmlFor={nameId}>Name</Label>
          <Input
            id={nameId}
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            maxLength={MAX_DISPLAY_NAME_LENGTH}
            autoComplete="name"
            className="mt-1"
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Shown in the header and at the top of the mail we send you.
          </p>
        </div>
        <div>
          <Label htmlFor={passwordId}>Current password</Label>
          <Input
            id={passwordId}
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            autoComplete="current-password"
            className="mt-1"
          />
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        <Button type="submit" variant="outline" disabled={submitting}>
          {submitting ? "Saving…" : "Save"}
        </Button>
      </div>
    </form>
  );
}

/** A 422 here can only be the name — the password is any string — so it is named; every other
 *  refusal reads as the other password-checked forms' do. */
function displayNameMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 422) {
    return `A name is 1 to ${MAX_DISPLAY_NAME_LENGTH} characters on one line.`;
  }
  return accountChangeMessage(error);
}
