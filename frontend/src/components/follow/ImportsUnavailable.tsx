import { useAuth } from "@/components/AuthContext";
import { LockedPanel } from "./access";
import { ConfirmEmailPanel } from "./ConfirmEmail";

/**
 * What stands in for an import where the account cannot start one: `/me/import`, behind
 * `RequireEntitled`, and the import step of `/welcome` (FT-25, FT-29).
 *
 * Imports are **locked** for a free account. An entitled account only gets here with an
 * unverified address, which the import routes refuse too (FT-4), and it needs its address
 * confirmed rather than an offer of what it already has.
 */
export function ImportsUnavailable({ headingLevel }: { headingLevel: "h1" | "h2" }) {
  const { user } = useAuth();
  if (user?.entitled) return <ConfirmEmailPanel headingLevel={headingLevel} />;
  return (
    <LockedPanel heading="Imports are part of the subscription" headingLevel={headingLevel}>
      <p className="mt-2 text-sm text-muted-foreground">
        Bring your Letterboxd or TMDB watchlist in and follow every film on it at once.
      </p>
    </LockedPanel>
  );
}
