import { Link } from "react-router";
import { useActiveImport } from "@/api/imports";
import { useFollowAccess } from "@/components/follow/access";

/**
 * The timeline's one line about an import whose list is waiting on the user (NEU-1452).
 *
 * The timeline is where Done sends them, and an import that stopped at `awaiting_review` has
 * followed nothing (EF-22), so an empty or unchanged feed would otherwise read as the import
 * having done nothing. A `queued` or `running` job says nothing here: there is nothing to do yet,
 * and progress is the import page's to show. The link goes to `/me/import`, which restores the
 * open import whichever page started it (IO-15).
 *
 * No count of films, on purpose: a list whose every row is greyed out still has to be confirmed,
 * and "0 films to review" would read as nothing to do. Nothing while the read is pending or
 * failed — the page already stands on its own without it.
 *
 * Asks only for an entitled reader, the only one the route answers: imports are locked for a free
 * account, whose timeline this is on too.
 */
export function PendingImportNotice() {
  const { data: open } = useActiveImport(useFollowAccess() === "ready");
  if (open?.status !== "awaiting_review") return null;

  return (
    <div role="status" className="mt-4 rounded-lg border border-border bg-muted/30 p-4">
      <p className="text-sm text-foreground">
        Your import is waiting for you to review its list. Nothing is followed until you confirm it.{" "}
        <Link to="/me/import" className="font-medium underline underline-offset-4">
          Review the list
        </Link>
      </p>
    </div>
  );
}
