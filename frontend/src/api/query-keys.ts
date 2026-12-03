import type { CalendarKind } from "@/lib/calendar";

/** The cache keys for the account-scoped collections, kept in one module because several of
 *  them have writers on both sides of the `AuthContext` ↔ `api/me` import edge: the hooks in
 *  `api/me.ts` read `useAuth`, so `AuthContext` cannot import a key back from there without
 *  closing the cycle. Spelling a key inline at a call site instead is a cache nothing
 *  invalidates, so every caller takes it from here.
 *
 *  `followsKey` sits under `["me"]`, the account query's own key, so `AuthContext.refresh()`
 *  — which invalidates that prefix — refreshes the follow graph alongside the account it
 *  belongs to. `timelineKey` deliberately does not: the timeline is a page of the feed rather
 *  than a property of the account, it is paged (so its keys carry a limit and an offset), and a
 *  re-read of `/me` should not throw away pages the reader has already asked for. It is invalidated explicitly, by the follow mutations and by logout.
 */
export const followsKey = ["me", "follows"] as const;
/** Under `["me"]` with the follow list: the settings row is subscriber-only (D-39), so a
 *  refresh of the account — which is what flips `entitled` — is exactly when it needs
 *  re-reading. */
export const settingsKey = ["me", "settings"] as const;
export const timelineKey = ["timeline"] as const;
/** The account's live sessions (AM-6). Under `["me"]` because they are a property of the
 *  account; logout removes the key, since the list carries IP addresses that the next reader
 *  on this tab must not see. */
export const sessionsKey = ["me", "sessions"] as const;
/** The account's own waitlist membership (WL-12, WL-19). Under `["me"]` because it is a
 *  property of the account; logout removes it, so the next account on this tab is never shown
 *  this one's place on the list. Every `WaitlistControl` on a page reads it, and a join or a
 *  leave writes its answer here, so they all agree. */
export const waitlistKey = ["me", "waitlist"] as const;
/** The admin's view of the whole waitlist (WL-20), paged. Here rather than in
 *  `api/waitlist-admin.ts` because `api/invites.ts` invalidates it too, and that module is the
 *  one `waitlist-admin.ts` imports from: a mint on `/admin/invites` hinted to a waitlist address
 *  gives that row an outstanding code, which a stale page would show as "Mint invite" (WL-21). */
export const waitlistAdminKey = ["admin-waitlist"] as const;

/** The key for one page of `GET /me/timeline`. Every page shares the `timelineKey` prefix, so
 *  invalidating that one key refreshes all of them. */
export const timelinePageKey = (limit: number, offset: number) =>
  [...timelineKey, limit, offset] as const;

/** One import job's poll key (NEU-1356). Outside the `["me"]` prefix deliberately: a job is a
 *  one-off piece of work with its own lifecycle, and a refresh of the account — which the
 *  import itself triggers when it finishes — must not cancel or restart the poll that is
 *  watching it. */
export const importJobKey = (jobId: string) => ["import-job", jobId] as const;

/** The caller's one **open import**, whatever its id (NEU-1452, `GET /me/import/active`). Under
 *  `["me"]`, unlike `importJobKey`: which import is open is a property of the account rather
 *  than of one job, so an entitlement flip — `AuthContext.refresh()` — should re-read it. Login
 *  and logout write `["me"]` directly rather than refreshing it, so logout removes this key
 *  itself, as it does the timeline's. The job's own poll stays outside the prefix for the reason
 *  above. */
export const activeImportKey = ["me", "import", "active"] as const;

/** The reader's **My films** calendar (NEU-1412, EF-14). Under `followsKey`, not beside
 *  `timelineKey`: with the watchlist retired the calendar is a *view of the title follows*, so
 *  following or unfollowing a film — which already invalidates the `["me","follows"]` prefix
 *  in `useToggleFollow` — must refresh it without any new wiring, and a re-read of the
 *  account, which is what flips `entitled`, drops it with the list it belongs to.
 *
 *  The timeline's reasoning about paged keys does not carry over: it is invalidated by *follow*
 *  mutations, which have no natural prefix over it, whereas this has one already. */
export const myFilmsCalendarKey = [...followsKey, "calendar"] as const;

/** The key for one page of `GET /me/calendar`, per calendar kind (NEU-1542). `limit`/`offset`
 *  count distinct release dates, as the public route's do (NEU-1411). Both kinds sit under
 *  `myFilmsCalendarKey`, so a follow change refreshes both. */
export const myFilmsCalendarPageKey = (kind: CalendarKind, limit: number, offset: number) =>
  [...myFilmsCalendarKey, kind, limit, offset] as const;

/** The first page of a public calendar kind fetched in the browser — the kind the page was not
 *  entered at, the first time a reader picks it (NEU-1542, D-1542.3). The loader's kind is
 *  whichever the address named (NEU-1544), and its page is never cached here. Outside `["me"]`:
 *  it is the same for everyone. */
export const publicCalendarFirstPageKey = (kind: CalendarKind, limit: number) =>
  ["calendar", kind, limit] as const;
