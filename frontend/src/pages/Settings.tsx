import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { useAuth } from "@/components/AuthContext";
import { AccountSection } from "@/components/settings/AccountSection";
import { CalendarSection } from "@/components/settings/CalendarSection";
import { ChangeEmailForm } from "@/components/settings/ChangeEmailForm";
import { ChangePasswordForm } from "@/components/settings/ChangePasswordForm";
import { DeleteAccountSection } from "@/components/settings/DeleteAccountSection";
import { DigestSection } from "@/components/settings/DigestSection";
import { DisplayNameForm } from "@/components/settings/DisplayNameForm";
import { ExportSection } from "@/components/settings/ExportSection";
import { FollowsSection } from "@/components/settings/FollowsSection";
import { LockedDeliverySection } from "@/components/settings/LockedDeliverySection";
import { SessionsSection } from "@/components/settings/SessionsSection";
import { SettingsGroup } from "@/components/settings/SettingsGroup";
import { SubscriptionSection } from "@/components/settings/SubscriptionSection";

/**
 * `/me/settings` — the account and how it hears from us (NEU-1382).
 *
 * Under `RequireAuth` but deliberately not under `RequireEntitled`: the account basics —
 * address, verification, password — belong to every signed-in account, and an account without
 * a grant needs somewhere to change its password. Only the delivery block is subscriber
 * functionality, so only that block is replaced by the locked panel (D-41).
 *
 * The sections sit in groups, in a fixed order (AM-1, AM-2): Account, Subscription, Security,
 * Delivery, then Your data. A group with no section in it is not rendered, which is why
 * `SubscriptionSection` brings its own. Your data holds the export, then Delete
 * account as its last section, for every account (AM-10, AM-20). Each section is its own
 * component under `components/settings/`; this page only composes them.
 */
export function Settings() {
  const { user } = useAuth();
  const unsubscribed = useUnsubscribeLanding();
  // `RequireAuth` has already sent an anonymous visitor away; this is the render before `/me`
  // resolves, and there is nothing to show about an account that has not arrived yet.
  if (!user) return null;

  return (
    <div className="mx-auto max-w-3xl p-8">
      <h1 className="text-2xl font-semibold">Settings</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Your account, and how we get in touch about the films you follow.
      </p>

      <SettingsGroup title="Account">
        <AccountSection user={user} />
        <DisplayNameForm currentName={user.display_name} />
        <ChangeEmailForm currentEmail={user.email} />
      </SettingsGroup>

      <SubscriptionSection user={user} />

      <SettingsGroup title="Security">
        <ChangePasswordForm />
        <SessionsSection />
      </SettingsGroup>

      <SettingsGroup title="Delivery">
        {user.entitled ? (
          <>
            <DigestSection unsubscribed={unsubscribed} />
            <CalendarSection />
            <FollowsSection />
          </>
        ) : (
          <LockedDeliverySection />
        )}
      </SettingsGroup>

      <SettingsGroup title="Your data">
        <ExportSection />
        <DeleteAccountSection />
      </SettingsGroup>
    </div>
  );
}

/**
 * Whether this visit is the landing from the digest's unsubscribe link, which the backend
 * answers with a redirect to `/me/settings?digest=off` (DC-10).
 *
 * Read once, then the parameter is dropped from the URL by `replace` — so a reload has nothing
 * left to read and Back does not return to it, which is what makes the notice show once. It is
 * dropped for every account, not only the ones that render the digest section: a lapsed grant
 * can still click the link in an old mail.
 */
function useUnsubscribeLanding(): boolean {
  const [params, setParams] = useSearchParams();
  const [landed] = useState(() => params.get("digest") === "off");

  useEffect(() => {
    if (!params.has("digest")) return;
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.delete("digest");
        return next;
      },
      { replace: true },
    );
  }, [params, setParams]);

  return landed;
}

export default Settings;
