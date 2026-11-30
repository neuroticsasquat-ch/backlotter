# bl: Imports & Onboarding — project spec

**Status:** approved design, 2026-11-30. Milestones and tickets in §6.
**Builds on:** the Consumer Pivot project spec's D-15 (Letterboxd import), D-16 (TMDB account
import), D-17 (onboarding) and D-37 to D-41 (entitlement); the Entity Follows project spec's
EF-20 to EF-22 (what an import reads, and the review list); `NEU-1357-tmdb-account-import.md`;
the settings page as *bl: Account Management* left it (AM-1).
**Supersedes:** the last sentence of D-17, "Re-enterable from settings". Nothing else in those
specs is reopened.
**Repo:** `backlotter` (backend at the root, frontend under `frontend/`)
**Glossary:** `CONTEXT.md` → **Import**, **Open import**, **Onboarding**. Use those terms.

This document is the project-wide spec that `/personal:implementit` falls back to for any
ticket in the project. It records the outcome of the project-shaping interview held with Tom
on 2026-11-30 (a `/grilling` pass inside `/projectit`): every decision, what already exists,
and the milestone contracts.

---

## 1. Purpose

Importing a watchlist is reachable today only through "Redo onboarding", a link in the account
menu and on the settings page that replays the whole sign-up flow at `/welcome`. "Onboarding"
is our word, not a reader's, and a subscriber who wants to import from Letterboxd six months
in should not have to walk through sign-up again to do it.

`/welcome` also does three jobs that have nothing to do with a new account: it is where every
TMDB approval returns, it is the only page that shows an import's progress and review list,
and sign-in sends any subscriber who follows nothing back to it. The last one means a
subscriber who skipped both steps is sent through them again at every sign-in.

This project gives imports a page of their own, linked from Settings, and makes onboarding
something an account is sent to once.

## 2. Scope

**In**

- A page at `/me/import`, "Import a watchlist", with both sources, the progress panel and the
  review list.
- The TMDB approval returns to the page that started it.
- A record on the account that onboarding was finished, a backfill for existing accounts, and
  a sign-in landing that reads it.
- Every link to `/welcome` removed or repointed: the two account menus, the settings page, the
  two empty states, the timeline's pending-import notice.
- A "Suggested people" section on `/me/follows`.
- User-facing wording: no "onboarding", no "library".

**Out**

- What an import does: its sources, what it reads, the alert window, the review list's rules
  (EF-20 to EF-22 stand).
- A history of past imports. The "Last imported from @user" line on the TMDB control stays as
  it is; Letterboxd gets no equivalent.
- Suggestions for studios, franchises or films.
- Sending an already signed-in account to onboarding the moment its grant arrives. It happens
  at the next sign-in (IO-10), as today.
- Redirecting `/welcome` for an account that has finished (IO-11).
- An ADR. The change is cheap to reverse and this spec is its record.

## 3. Goals and acceptance (project level)

- A subscriber can start a Letterboxd or a TMDB import, watch it run and confirm its review
  list without visiting `/welcome`, starting from a link on `/me/settings`.
- An account that has reached the last onboarding step is never sent to `/welcome` again by
  the app, whatever it follows.
- An account granted access after sign-up is sent to `/welcome` at its first sign-in after the
  grant, and not at the one after it has reached the last step.
- No page links to `/welcome`. Only sign-up and the sign-in landing navigate there.
- A TMDB approval started on `/me/import` returns to `/me/import`; one started on `/welcome`
  returns to `/welcome`.
- `grep -ri "onboarding\|library"` over the user-facing strings of `frontend/src` finds
  nothing (code identifiers and comments may keep "onboarding").

## 4. What already exists (do not rebuild)

| Thing | Where | Note |
|---|---|---|
| Onboarding page | `frontend/src/pages/Welcome.tsx`, route `welcome` under `RequireAuth` | Three steps held in component state: Import, People, Done. Renders `LockedWelcome` for an account without a grant |
| Import step | `components/onboarding/ImportStep.tsx` | Letterboxd upload (zip or `watchlist.csv`, 5 MB), mounts `TmdbConnect`, renders `ImportProgress` and the review list |
| TMDB control | `components/onboarding/TmdbConnect.tsx` | An anchor to `tmdbStartUrl()`; shows "Last imported from @user" from `lib/tmdb-import.ts` |
| Progress and review | `components/onboarding/ImportProgress.tsx` | Every status of a job, including `awaiting_review` and its Confirm |
| TMDB return leg | `useTmdbReturn` in `Welcome.tsx` | Reads `tmdb=callback`, `request_token`, `approved`; clears the query before posting; fires once (a request token is spent on first use) |
| Open-import restore | `useOpenImport` in `Welcome.tsx`; `useActiveImport` in `api/imports.ts` | `GET /me/import/active`, 204 when there is none |
| Import API | `routers/imports.py` (`/me/import`, `/me/import/active`, `/me/import/{id}`, `/{id}/confirm`), `routers/imports_tmdb.py` (`/me/import/tmdb/start`, `/callback`) | All behind `entitled`; `start` and the upload share the `import` rate-limit bucket |
| TMDB return address | `Settings.tmdb_redirect_url`, env `TMDB_REDIRECT_URL` | One fixed URL, `…/welcome?tmdb=callback`. Replaced by IO-5 |
| Frontend origin | `Settings.public_base_url`, env `PUBLIC_BASE_URL` | No trailing slash; already used for mail links |
| People step | `components/onboarding/PeopleStep.tsx`, `PersonTile.tsx`; `usePopularPeople()` | `GET /people/popular`, the 30 most popular people with a photo |
| Follows page | `pages/MyFollows.tsx` under `RequireEntitled` | Has `FollowEntitySearch` for people, studios and franchises |
| Sign-in landing | `landingFor` in `pages/Login.tsx` | Entitled and follows nothing → `/welcome`, else `/` (NEU-1358). A `next` parameter wins over it |
| Sign-up landing | `pages/Signup.tsx` | Always `navigate("/welcome")` |
| Links to `/welcome` | `components/layout/AccountMenu.tsx`, `HeaderAccount.tsx`, `components/settings/LibrarySection.tsx`, `components/feed/TimelinePage.tsx` (`EmptyTimeline`), `components/calendar/CalendarView.tsx`, `components/onboarding/PendingImportNotice.tsx` | All six are changed by this project |
| "Is this account X?" modules | `app/verification.py`, `app/entitlements.py`, `app/deletion.py` | Each is the single reader of its column. IO-7 adds a fourth |
| `/me` payload | `UserOut` / `AuthedUserOut` in `app/dto.py`; `AuthedUser` in `frontend/src/api/types.ts` | Carries derived booleans (`email_verified`, `entitled`), never the timestamps |
| Data export | `app/services/export_service.py`, `ExportAccount` | The account block carries the raw timestamps (AM-11) |

## 5. Decisions (from the interview)

### The import page

**IO-1 Imports have their own page.** Route `me/import`, page module `pages/ImportWatchlist.tsx`,
client-only, under `RequireAuth` and `RequireEntitled` beside `me/follows`. An account without
a grant gets the locked panel that gate already renders. The page's heading is
**Import a watchlist**.

Rejected: rendering the controls, the progress bar and the review list inside a settings
section. The review list can run to hundreds of rows and would sit in the middle of the
settings page, and the TMDB return and the timeline notice would have no single place to land.

**IO-2 What the page shows.** In this order:

1. A sentence saying what an import does: it reads a watchlist, shows the films on it that are
   still to come, and follows only the ones the reader confirms.
2. The two sources at equal weight, each in its own block with its own heading: **Letterboxd**
   (the upload box) and **TMDB** (the connect link, with its "Last imported from" line). The
   TMDB block is no longer headed "Import from TMDB instead".
3. The open import, when there is one: progress while it is queued or running, the review list
   and Confirm at `awaiting_review`.
4. After Confirm: the job's own result line, with links to the timeline (`/`) and to
   `/me/follows`. The source blocks stay on the page, so another import can be started.

The page restores the account's open import on arrival and finishes a TMDB return, exactly as
`/welcome` does today. `useOpenImport` and `useTmdbReturn` move out of `Welcome.tsx` into a
module both pages import; neither page keeps a private copy. The upload box likewise becomes a
component both `ImportStep` and the page render. Starting an import while one is open still
answers 409 and the page shows the existing message.

**IO-3 Onboarding keeps its import step.** Step 1 of `/welcome` still offers both sources and
still shows progress and the review list. Only its wording changes (IO-13).

### The TMDB return

**IO-4 An approval returns to the page that started it.** `GET /me/import/tmdb/start` takes a
query parameter `from`, one of `welcome` or `import`. Any other value is a 422. The frontend
passes it on both pages: `tmdbStartUrl("welcome")` from `ImportStep`, `tmdbStartUrl("import")`
from the import page.

**IO-5 The return addresses are built, not configured.** The backend sends TMDB
`{PUBLIC_BASE_URL}/welcome?tmdb=callback` or `{PUBLIC_BASE_URL}/me/import?tmdb=callback`. The
`tmdb_redirect_url` setting and the `TMDB_REDIRECT_URL` variable are removed from `config.py`
and `.env.example`. `from` defaults to `welcome`, so the frontend in production before this
project ships (which sends no parameter and handles the return on `/welcome`) keeps working
when the backend deploys first.

Rejected: one return page for both. A new account that picks TMDB in step 1 would land on the
import page and leave onboarding. Also rejected: keeping the one setting and forwarding from
`/welcome`, because the approval is spent on first use and a forward is one more place to
lose it.

`POST /me/import/tmdb/callback` is unchanged.

### The onboarding record

**IO-6 Onboarding is finished when the account reaches the last step.** That is the
"That is everything" step, reached by continuing or by skipping. An account that leaves
earlier has not finished and is sent to `/welcome` again at its next sign-in.

**IO-7 The record is a timestamp on the account.** `app.user.onboarded_at`,
`timestamptz NULL`. NULL means not finished. A new module `app/onboarding.py` is the single
reader of the column and exports `is_onboarded(user) -> bool`, on the pattern of
`app/entitlements.py`. `UserOut` gains `onboarded: bool`, so every authed response carries it;
the frontend's `AuthedUser` gains the same field. The data export's `ExportAccount` gains
`onboarded_at` (the raw timestamp, as AM-11 does for the others). The admin users page does not
show it.

**IO-8 `POST /me/onboarding/complete` sets it.** No body. Requires a session and the CSRF
header, and an entitled account (403 `entitlement_required` otherwise, through the existing
`entitled` dependency). Answers 200 with the `UserOut`, so the caller can replace its cached
account. Sets `onboarded_at` to now only when it is NULL: a second call changes nothing and
still answers 200. No rate limit, as `PATCH /me` has none.

**IO-9 Existing accounts with access are marked.** The migration that adds the column sets
`onboarded_at = now()` for every row whose `entitled_until` is in the future. Every other row
stays NULL. A granted account that has never signed in since its grant is therefore not shown
onboarding; that was accepted.

Rejected: marking only accounts that follow something or have imported, which matches the old
rule exactly but sends some existing subscribers through the steps once more.

**IO-10 Who is sent to `/welcome`.** Two navigations, and no links:

- Sign-up navigates to `/welcome`, as today.
- Sign-in without a `next` parameter lands on `/welcome` when the account is entitled and not
  onboarded, and on `/` otherwise. `landingFor` reads the two booleans on the sign-in reply and
  no longer fetches the follows list.

An account without a grant that signs up sees the locked panel and stays not onboarded, since
IO-8 refuses it. Its first sign-in after a grant lands on `/welcome`.

**IO-11 `/welcome` is not closed.** An account that has finished can still open `/welcome` by
its address and walk the steps again. Nothing redirects it. Reaching the last step again calls
IO-8 again, which changes nothing.

**IO-12 The last step does the marking.** `DoneStep` calls IO-8 once on mount when the account
is not yet onboarded, and writes the reply into the `["me"]` query. A failed call shows nothing
and is not retried: the account stays unmarked and the next sign-in offers the steps again.

### Links and wording

**IO-13 No user-facing text says "onboarding" or "library".** Code identifiers, file names and
comments may keep "onboarding". The strings that change:

| Where | Now | Becomes |
|---|---|---|
| `AccountMenu`, `HeaderAccount` | "Redo onboarding" link | removed, nothing in its place |
| Settings section heading | "Your library" | "Your follows" |
| Settings section, second link | "Redo onboarding — import a library and pick people to follow again." | "Import a watchlist — from Letterboxd or TMDB." → `/me/import` |
| Settings section | the inline TMDB control | removed (it is on the import page) |
| `ImportProgress`, running | "Importing your library…" | "Importing your films…" |
| `ImportProgress`, hint | "…so a large library takes a few minutes…" | "…so a long watchlist takes a few minutes…" |
| `CalendarView` empty state | "…or import your library to fill this in." | "…or import a watchlist to fill this in." |
| `LockedWelcome` | "Following people and importing your library are part of the subscription…" | "Following people and importing a watchlist are part of the subscription…" |
| `LockedWelcome` | "When your access arrives, come back here and we will set your timeline up in two steps." | "When your access arrives, your next sign-in starts with two quick steps to set your timeline up." |
| `DoneStep`, no follows | "…and you can come back here whenever you like." | "…and you can import a watchlist from Settings whenever you like." |
| `StepIndicator` `aria-label` | "Onboarding progress" | "Setup progress" |

"Watchlist" names the list held at Letterboxd or TMDB and nothing of ours (the glossary
retired it for the reader's own films). So the text says "a watchlist", or "your Letterboxd
watchlist" / "your TMDB watchlist" where the source is named, and never a bare
"your watchlist". The settings component is renamed with its heading
(`LibrarySection` → `FollowsSection`).

**IO-14 The empty states name the two real actions.**

- `EmptyTimeline`: three buttons, "Import a watchlist" (`/me/import`, primary),
  "Find people to follow" (`/me/follows`, outline) and the existing "Browse all updates".
- The empty My films calendar: "Import a watchlist" (`/me/import`) in place of "Get started",
  beside the existing browse link.

The same buttons for every entitled account, onboarded or not.

**IO-15 The timeline's pending-import notice opens the import page.** "Review the list" links
to `/me/import`, which restores the open import (IO-2).

### Suggested people

**IO-16 The people grid also lives on the Follows page.** A section headed
**Suggested people** below the follows list on `/me/follows`, collapsed by default and present
on every visit, whatever the account follows. Opening it loads `usePopularPeople()` (not before)
and shows the tiles with `PersonTile`. It has no search of its own: the page's search box is
above it.

People the account already follows when the section is opened are left out. A person followed
from a tile stays in the grid, shown as followed, so the follow can be undone in place; they
are gone the next time the section is opened. When nobody is left to suggest the section says
"You already follow everyone we would suggest."

`PeopleStep` in onboarding is unchanged.

## 6. Milestones and shared contracts

Linear project: *bl: Imports & Onboarding* (P-NEU-118). Order is deploy order. The three
milestones do not depend on each other, so the order is a preference.

### M1 — Imports from Settings

A subscriber can start either import, watch it run and confirm its review list from a page
linked on Settings. Nothing links to `/welcome` any more.

**Shared contracts**

- The page is at `/me/import`, headed "Import a watchlist", under `RequireAuth` and
  `RequireEntitled` (IO-1).
- `GET /me/import/tmdb/start?from=welcome|import`. Default `welcome`; any other value is a 422
  (IO-4).
- TMDB is sent `{PUBLIC_BASE_URL}/welcome?tmdb=callback` or
  `{PUBLIC_BASE_URL}/me/import?tmdb=callback`. `TMDB_REDIRECT_URL` is removed (IO-5).
- The frontend calls `tmdbStartUrl("welcome")` from onboarding's import step and
  `tmdbStartUrl("import")` from the import page.
- `useOpenImport` and `useTmdbReturn` live in one module both pages import (IO-2).
- Wording follows the IO-13 table.

### M2 — Onboarding once

An account that reaches the last onboarding step is never sent to `/welcome` again. An account
granted access later is sent there once, at its first sign-in after the grant.

**Shared contracts**

- `app.user.onboarded_at`, `timestamptz NULL`; `app/onboarding.py` is its single reader (IO-7).
- The migration marks every row whose `entitled_until` is in the future (IO-9).
- `UserOut` carries `onboarded: bool`; the frontend's `AuthedUser` gains the same field (IO-7).
- `POST /me/onboarding/complete`: no body, session + CSRF + entitled, 200 with the `UserOut`,
  sets the timestamp only when it is NULL (IO-8).
- Sign-in without `next` lands on `/welcome` only when `entitled && !onboarded` (IO-10).

### M3 — Suggested people

The popular-people grid is also on the Follows page, as a collapsed "Suggested people" section
below the list. No contract crosses tickets: it reuses `usePopularPeople()` and `PersonTile`
unchanged (IO-16).

### Ticket map

| Milestone | Story | Ticket | What | Blocked by |
|---|---|---|---|---|
| M1 | NEU-2612 | NEU-2615 | `[backend]` TMDB approval returns to the page that started it; `TMDB_REDIRECT_URL` retired (IO-4, IO-5) | none |
| M1 | NEU-2612 | NEU-2616 | `[frontend]` Import page at `/me/import` (IO-1 to IO-3, the `ImportProgress` rows of IO-13) | NEU-2615 |
| M1 | NEU-2612 | NEU-2617 | `[frontend]` Settings link, "Redo onboarding" removed, empty states, wording (IO-13 to IO-15) | NEU-2616 |
| M2 | NEU-2613 | NEU-2618 | `[backend]` The onboarded record (IO-7 to IO-9) | none |
| M2 | NEU-2613 | NEU-2619 | `[frontend]` The last step marks the account; sign-in landing (IO-10 to IO-12, the `DoneStep` row of IO-13) | NEU-2618 |
| M3 | NEU-2614 | NEU-2620 | `[frontend]` "Suggested people" on `/me/follows` (IO-16) | none |

No ticket carries the `planit` label: each implements straight off this spec.

## 7. Prerequisites and deploy notes

- **Order:** backend before frontend for both halves. IO-5's default and IO-7's additive field
  make each backend change safe under the frontend already in production.
- **Before the IO-4/IO-5 backend change deploys:** confirm `PUBLIC_BASE_URL` in Coolify is
  `https://backlotter.com` with no trailing slash. TMDB will be sent addresses built from it.
- **After it deploys:** delete `TMDB_REDIRECT_URL` from the backend's environment in Coolify.
  It is ignored once the setting is gone; removing it keeps prod's variables honest.
- **Migration:** one revision adds `app.user.onboarded_at` and runs the IO-9 backfill. The
  model column goes in first; `tests/integration/test_migrations.py` proves the two agree.
- **Check after the IO-10 frontend deploy:** sign in as a granted account that follows nothing
  and was backfilled; it lands on `/`.

## 8. Open items (not blocking)

- `GET /people/popular` is capped at 30. A subscriber who follows all 30 sees the empty line in
  IO-16. Whether suggestions should go deeper, or be drawn from what the account follows, is a
  later question.
- An account signed in when its grant arrives is not sent to `/welcome` until its next
  sign-in. Unchanged from today.
