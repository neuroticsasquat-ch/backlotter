import { useEffect, useState } from "react";
import {
  DEFAULT_PAGE_SIZE,
  expiryState,
  oneYearOut,
  toExpiryInstant,
  useAdminUsers,
  useEndComp,
  useSetComp,
  type ExpiryState,
} from "@/api/users";
import type { AdminUser } from "@/api/types";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { formatEventDate } from "@/lib/format";

const STATE_STYLES: Record<ExpiryState, string> = {
  active: "bg-green-100 text-green-800",
  expired: "bg-amber-100 text-amber-800",
  none: "",
};

/** A date something runs to. A lapsed one renders as expired rather than as never set, and
 *  never disappears from the list: extending a lapsed comp and giving a first one are
 *  different decisions. */
function UntilDate({ until, none }: { until: string | null; none: string }) {
  if (until === null) return <span className="text-muted-foreground">{none}</span>;
  const state = expiryState(until);
  return (
    <span className={`inline-block rounded px-2 py-0.5 text-xs font-medium ${STATE_STYLES[state]}`}>
      {state === "expired" ? "Expired " : "Until "}
      {formatEventDate(until)}
    </span>
  );
}

/** Stripe's own word for the status, unstyled and untranslated, so it can be looked up there. */
function SubscriptionCell({ row }: { row: AdminUser }) {
  if (row.subscription_status === null) {
    return <span className="text-muted-foreground">none</span>;
  }
  return (
    <>
      {row.subscription_status}
      {row.subscription_plan && ` (${row.subscription_plan})`}
    </>
  );
}

function CompControls({ row }: { row: AdminUser }) {
  const [date, setDate] = useState(() => oneYearOut());
  const setComp = useSetComp();
  const endComp = useEndComp();
  const live = expiryState(row.comp_until) === "active";
  const busy = setComp.isPending || endComp.isPending;

  return (
    <div className="mt-1 flex flex-wrap items-center gap-2">
      <input
        type="date"
        aria-label={`Comp until for ${row.email}`}
        value={date}
        disabled={busy}
        onChange={(e) => setDate(e.target.value)}
        className="rounded border px-2 py-1 text-sm disabled:opacity-50"
      />
      <Button
        size="sm"
        aria-label={live ? `Extend the comp for ${row.email}` : `Give a comp to ${row.email}`}
        disabled={busy || date === ""}
        onClick={() => setComp.mutate({ userId: row.id, compUntil: toExpiryInstant(date) })}
      >
        {live ? "Extend" : "Give"}
      </Button>
      {row.comp_until !== null && (
        <ConfirmDialog
          trigger={
            <Button
              size="sm"
              variant="destructive"
              aria-label={`End the comp for ${row.email}`}
              disabled={busy}
            >
              End
            </Button>
          }
          title="End this comp?"
          // Conditional wording rather than a check on the status: the row outlives the
          // subscription, so a status alone does not say that it still gives access.
          description={`${row.email} loses access immediately${
            row.subscription_status === null ? "" : ", unless their subscription still gives it"
          }. Their follows and settings are kept, so a later comp restores the account as it was.`}
          confirmLabel="End comp"
          onConfirm={() => endComp.mutate({ userId: row.id })}
        />
      )}
    </div>
  );
}

export function AdminUsers() {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);

  // Debounced so a search is one request per pause, not one per keystroke. The page falls
  // back to the first page whenever the query changes — offset 3 of the old result set says
  // nothing about the new one.
  useEffect(() => {
    const t = setTimeout(() => {
      setQuery(search.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(t);
  }, [search]);

  const { data, isLoading, isError, error } = useAdminUsers({ q: query, offset });

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + items.length < total;

  return (
    <div className="mx-auto max-w-6xl p-8">
      <h1 className="text-2xl font-semibold">Users</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        An account has access until the later of its comp and its subscription ends. Give, extend or
        end a comp here; a subscription is changed in Stripe.
      </p>

      <div className="mt-4 flex flex-wrap items-center gap-4">
        <input
          type="search"
          aria-label="Search accounts"
          placeholder="Search by email…"
          // The backend caps `q` at 320 (an email's max length); a longer one is a 422, not
          // a search with no results.
          maxLength={320}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="rounded border px-2 py-1 text-sm"
        />
      </div>

      {isLoading && <p className="mt-4 text-muted-foreground">Loading accounts…</p>}

      {isError && (
        <p className="mt-4 text-red-600">
          Failed to load accounts{error instanceof Error ? `: ${error.message}` : ""}.
        </p>
      )}

      {data && items.length === 0 && (
        <p className="mt-4 text-muted-foreground">
          {query ? "No accounts match your search." : "No accounts yet."}
        </p>
      )}

      {items.length > 0 && (
        <>
          <table className="mt-4 w-full text-left text-sm">
            <thead>
              <tr className="border-b">
                <th className="py-2 pr-4 font-medium">Email</th>
                <th className="py-2 pr-4 font-medium">Signed up</th>
                <th className="py-2 pr-4 font-medium">Verified</th>
                <th className="py-2 pr-4 font-medium">Comp until</th>
                <th className="py-2 pr-4 font-medium">Subscription</th>
                <th className="py-2 pr-4 font-medium">Access until</th>
                <th className="py-2 font-medium">Admin</th>
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr key={row.id} className="border-b align-top">
                  <td className="py-2 pr-4">
                    <span className="font-medium">{row.email}</span>
                    {/* AM-23: an account pending deletion has stopped signing in and getting
                        mail; this is the admin's answer to "why did my digests stop?". */}
                    {row.purge_after !== null && (
                      <p className="mt-0.5 text-xs text-amber-800">
                        Pending deletion, purges {formatEventDate(row.purge_after)}
                      </p>
                    )}
                  </td>
                  <td className="py-2 pr-4">{formatEventDate(row.created_at)}</td>
                  <td className="py-2 pr-4">
                    {row.email_verified_at ? (
                      formatEventDate(row.email_verified_at)
                    ) : (
                      <span className="text-muted-foreground">Unverified</span>
                    )}
                  </td>
                  <td className="py-2 pr-4">
                    <UntilDate until={row.comp_until} none="No comp" />
                    <CompControls row={row} />
                  </td>
                  <td className="py-2 pr-4">
                    <SubscriptionCell row={row} />
                  </td>
                  <td className="py-2 pr-4">
                    <UntilDate until={row.entitled_until} none="No access" />
                  </td>
                  <td className="py-2">
                    {row.is_admin ? "Admin" : <span className="text-muted-foreground">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="mt-4 flex items-center gap-4 text-sm text-muted-foreground">
            <span>
              {offset + 1}–{offset + items.length} of {total}
            </span>
            <Button
              size="sm"
              variant="outline"
              disabled={!hasPrev}
              onClick={() => setOffset((o) => Math.max(0, o - DEFAULT_PAGE_SIZE))}
            >
              Previous
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={!hasNext}
              onClick={() => setOffset((o) => o + DEFAULT_PAGE_SIZE)}
            >
              Next
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

export default AdminUsers;
