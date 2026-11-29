import { useId, useState } from "react";

import * as authApi from "@/api/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { accountChangeMessage } from "./account-change-message";
import { sectionClass, sectionHeadingClass } from "./styles";

/**
 * Start moving the account to a new address (NEU-1341). Nothing changes here: the new address
 * gets a link, and the account moves when it is opened at `/email-change`. The password is
 * asked for even on an authed page because an address change is the one edit that takes the
 * account with it.
 */
export function ChangeEmailForm({ currentEmail }: { currentEmail: string }) {
  const headingId = useId();
  const emailId = useId();
  const passwordId = useId();
  const [newEmail, setNewEmail] = useState("");
  const [password, setPassword] = useState("");
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await authApi.requestEmailChange({ new_email: newEmail, current_password: password });
      setSentTo(newEmail);
      setNewEmail("");
      setPassword("");
    } catch (err) {
      setError(accountChangeMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={onSubmit} aria-labelledby={headingId} className={sectionClass}>
      <h3 id={headingId} className={sectionHeadingClass}>
        Change your email
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">
        We send a confirmation link to the new address. Nothing changes until you open it.
      </p>

      {sentTo && (
        <p role="status" className="mt-3 text-sm text-foreground">
          Check <strong>{sentTo}</strong> for a confirmation link. Until you open it, mail keeps
          going to {currentEmail}.
        </p>
      )}

      <div className="mt-4 space-y-4">
        <div>
          <Label htmlFor={emailId}>New email</Label>
          <Input
            id={emailId}
            type="email"
            value={newEmail}
            onChange={(e) => setNewEmail(e.target.value)}
            required
            autoComplete="email"
            className="mt-1"
          />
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
          {submitting ? "Sending…" : "Send confirmation link"}
        </Button>
      </div>
    </form>
  );
}
