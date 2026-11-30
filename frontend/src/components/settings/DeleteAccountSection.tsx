import { useId, useState } from "react";
import { useNavigate } from "react-router";

import { useAuth } from "@/components/AuthContext";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ACCOUNT_DELETION_GRACE_DAYS } from "@/lib/account-deletion";
import { accountChangeMessage } from "./account-change-message";

/**
 * Ask for the account to be deleted (AM-20, ADR-0030). The last section of Your data, set apart
 * by its red border because it is the one control on the page that ends the account.
 *
 * Nothing is removed at once: the account goes pending deletion for the grace period, and
 * signing in before then offers to restore it (AM-21). On success this tab is signed out as
 * logout signs it out, and `/login` is told the date so it can say it.
 *
 * Open to every signed-in account (AM-3), entitled or not.
 */
export function DeleteAccountSection() {
  const headingId = useId();
  const passwordId = useId();
  const { deleteAccount } = useAuth();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onConfirm(): Promise<boolean> {
    setError(null);
    setSubmitting(true);
    try {
      // Committed synchronously: React Router renders its navigations in a transition, and the
      // sign-out that follows is an urgent update, which would otherwise render this guarded
      // page signed out first and let `RequireAuth` redirect without the date.
      await deleteAccount(password, (purgeAfter) =>
        navigate("/login", { state: { purgeAfter }, flushSync: true }),
      );
      return true;
    } catch (err) {
      setError(accountChangeMessage(err));
      return false;
    } finally {
      setSubmitting(false);
    }
  }

  function onOpenChange(open: boolean) {
    if (open) return;
    setPassword("");
    setError(null);
  }

  return (
    <section aria-labelledby={headingId} className="mt-4 rounded-lg border border-red-600/50 p-6">
      <h3 id={headingId} className="text-lg font-semibold text-red-600">
        Delete account
      </h3>
      <p className="mt-1 text-sm text-muted-foreground">When you delete your account:</p>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
        <li>you are signed out everywhere at once;</li>
        <li>nothing is sent to you from then on;</li>
        <li>
          you have {ACCOUNT_DELETION_GRACE_DAYS} days to change your mind, by signing in again;
        </li>
        <li>after that, everything is removed: your account, your follows and your settings.</li>
      </ul>

      <div className="mt-4">
        <ConfirmDialog
          trigger={
            <Button type="button" variant="destructive">
              Delete account
            </Button>
          }
          title="Delete your account?"
          description={`Enter your password to confirm. You will be signed out everywhere, and you have ${ACCOUNT_DELETION_GRACE_DAYS} days to sign in and keep the account.`}
          confirmLabel={submitting ? "Deleting…" : "Delete account"}
          confirmDisabled={submitting}
          onConfirmAsync={onConfirm}
          onOpenChange={onOpenChange}
        >
          <div className="mt-4">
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
            <p role="alert" className="mt-2 text-sm text-red-600">
              {error}
            </p>
          )}
        </ConfirmDialog>
      </div>
    </section>
  );
}
