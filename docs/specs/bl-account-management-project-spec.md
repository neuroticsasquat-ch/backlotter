# bl: Account Management — project spec

**Status:** approved design, 2026-11-29. Milestones and tickets in §6.
**Builds on:** the settings page and its account basics (NEU-1382), the email-change flow
(NEU-1341), the rate limiter (`NEU-1344-rate-limiter.md`), and the Consumer Pivot project
spec's D-18 (verification gates mail only), D-31 (the notify pass), D-34 (the iCal feed) and
D-37 to D-41 (entitlement). Nothing here reopens any of them.
**Repo:** `backlotter` (backend at the root, frontend under `frontend/`)
**Glossary:** `CONTEXT.md` → *Accounts*: **Pending deletion**, **Restore**, **Purge**,
**Data export**, **Session**. Use those terms.
**ADR:** `docs/adr/0030-account-deletion-is-a-pending-state-purged-on-a-schedule.md`

This document is the project-wide spec that `/personal:implementit` falls back to for any
ticket in the project. It records the outcome of the project-shaping interview held with Tom
on 2026-11-29 (a `/grilling` pass inside `/projectit`): every decision, what already exists,
and the milestone contracts.

---

## 1. Purpose

The Linear project was written on 2026-08-14, when the backend had change-password and
`DELETE /me` and the frontend had no account page at all. Since then `/me/settings` shipped
with change-email and change-password, so half of the original scope is done and the project's
premise ("no `/account` route") is false.

What is still missing is everything else an account's owner should be able to do without
writing to support: fix their display name, see where they are signed in and end a session,
take a copy of their data, and delete the account. The privacy policy already promises the
last two and routes them to an inbox.

Giving `DELETE /me` a button also forced a decision about what deletion is. It becomes a
14-day **pending deletion** that the owner can **restore**, ended by a scheduled **purge**
(ADR-0030).

## 2. Scope

**In**

- Display name: editable on the settings page, password-confirmed.
- Sessions: list live sessions, sign out one, sign out everywhere else.
- Data export: one JSON file of everything personal, password-confirmed.
- Deletion: the request, the notice mail, the login refusal and restore step, delivery
  suppressed while pending, the daily purge task (which also removes expired sessions).
- The settings page regrouped under four headings.
- `/admin/users` shows a pending account and its purge date.
- One sentence in privacy §10.

**Out**

- A visible subscription section. *bl: Subscription & Billing* adds it (AM-2 says where).
- Admin actions on a pending account: no admin restore, no admin purge.
- Hashing session ids at rest. `app.session.id` stays the raw cookie value.
- A reminder mail before the purge, and any mail at the purge.
- Rate limits on `PATCH /me` and `DELETE /me`. `POST /auth/password` has none today and these
  two match it; closing that gap for all three is a separate piece of work.
- What a deletion request does to a live subscription. Billing inherits it (ADR-0030).
- Moving the page. It stays at `/me/settings` (AM-1).

## 3. Goals and acceptance (project level)

- Every account operation the backend supports is reachable from `/me/settings`.
- A signed-in reader, entitled or not, can download a file holding everything the service
  records about them, and it contains no credential.
- A reader can ask for their account to be deleted, is told the date, and can get it back
  until then by signing in and confirming. After that date the account and everything keyed
  to it, including sign-in attempts against the address, is gone within one day.
- An account pending deletion is sent nothing and serves nothing.
- A reader can see every live session on their account and end any but their own.

## 4. What already exists (do not rebuild)

| Thing | Where | Note |
|---|---|---|
| The settings page | `frontend/src/pages/Settings.tsx`, route `me/settings` under `RequireAuth` | Sections: Account, Change email, Change password, then Digest / Calendar / Library for an entitled account or one locked panel |
| Change email | `POST /auth/email-change/request`, `/confirm`; `pages/EmailChange.tsx` | Done, NEU-1341 |
| Change password | `POST /auth/password` | Done. Drops every session, opens a new one, retires a pending email change |
| Delete | `DELETE /me`, `account_service.delete_account`, `user_repo.delete_user` | Password-checked hard delete. **No frontend caller.** Repurposed by AM-13 |
| Sessions | `app.session`: `id` (the raw cookie value, PK), `user_id`, `created_at`, `last_seen_at`, `expires_at`, `user_agent`, `ip` | `ip` and `user_agent` are captured at sign-in; `last_seen_at` is touched on every authed request. `session_repo` has `create`, `get_active`, `touch`, `delete`, `delete_all_for_user` |
| Display name | `app.user.display_name`; set only by `SignupRequest` (1 to 100 chars, no control characters) | Shown in the header and account menu, interpolated into every mail |
| Lockout | `app.login_attempt` (email, ip, attempted_at), failed sign-ins only, cleared on a successful one | Keyed by email, so the user cascade does not reach it |
| "Is this account X?" modules | `app/verification.py`, `app/entitlements.py` | Each is the single reader of its column and exports a predicate and a SQL clause. AM-13 adds a third |
| Deliverability | `notify_service.Recipient.deliverable`; `digest_sender`'s send-time re-check | Both are "verified and entitled" today |
| iCal feed | `GET /calendar/{token}.ics` in `routers/public.py` | Every way of not having a feed answers 404 |
| Scheduled tasks | `python -m upmovies.pipeline_run <mode>`, one Coolify slot and one `HEALTHCHECK_*_URL` deadman per mode | `_run_tracked_stage` opens an `ingest.run` row; `ingest.run.kind` is check-constrained |
| Transactional mail | `mail/templates/<name>/{subject.txt,body.txt,body.html}`; `reset_service.send` is the model | A failed send is logged and never fails the request |
| Rate limiting | `Depends(rate_limit("<bucket>"))`, settings `RATE_LIMIT_<BUCKET>` | Buckets today: signup, login, auth_request, import, public, ics, digest_unsubscribe, export, waitlist, waitlist_remove |
| Confirm dialog | `frontend/src/components/ui/confirm-dialog.tsx` | Use it; do not add a dialog library |
| `ApiError` | `frontend/src/api/client.ts` | Carries `status` and the parsed `body` |

## 5. Decisions (from the interview)

### The page

**AM-1 One page, four groups.** Everything stays on `/me/settings`. Nothing moves to
`/account`, and the digest unsubscribe landing (`/me/settings?digest=off`) is untouched. The
page gains group headings, in this order:

1. **Account**: the summary (email, verification status), display name, change email.
2. **Security**: change password, sessions.
3. **Delivery**: digest, calendar, library for an entitled account, or the one locked panel
   in their place, exactly as today. Library stays in this group because the locked panel
   replaces the three as a block.
4. **Your data**: export, delete account.

Group headings are `h2`; the existing section headings drop to `h3`. A group with no section
is not rendered, so "Your data" first appears with the first section that lands in it.
`Settings.tsx` is about
600 lines, so each new section is its own component file under
`frontend/src/components/settings/`, and the page file only composes them.

**AM-2 No subscription section.** Nothing is rendered for it. When Billing arrives its
section goes **between Account and Security**. A comment at that point in the page says so.

**AM-3 Open to every signed-in account.** None of this is subscriber functionality. The new
routes depend on `get_current_user`, never `entitled`, and the new sections render whether or
not `user.entitled`.

### Display name

**AM-4 `PATCH /me`, password-confirmed.** Body `{display_name, current_password}`,
`require_csrf`. `display_name` validates exactly as at signup: the constraint is lifted out of
`SignupRequest` into one shared annotated type that both models use, so the two cannot drift.
A wrong password is `401 invalid_credentials`. Success answers `AuthedUserOut` (the same shape
as `GET /me`, with the current CSRF token; the session is not rotated), and the frontend
writes it into the `["me"]` query so the header changes at once. Sending the current name is a
200, not an error.

The UI is a form in the Account group: the name prefilled, a current-password field, Save.
Errors render the way `ChangePasswordForm`'s do.

### Sessions

**AM-5 A session has a public handle.** `app.session.public_id`: `UUID`, `NOT NULL`,
`UNIQUE`, server default `gen_random_uuid()`, which also fills existing rows. The cookie
value never appears in any response.

**AM-6 The list is live sessions only.** `GET /me/sessions` answers
`{"items": [SessionOut]}` for sessions with `expires_at > now()`, the caller's own first, the
rest by `last_seen_at` descending.

```
SessionOut: id (the public_id), user_agent (raw, nullable), ip (string, nullable),
            created_at, last_seen_at, current (bool)
```

**AM-7 End one, or all the others.** Both `require_csrf`, neither asks for a password.

- `DELETE /me/sessions/{public_id}` → 204. An id that is unknown, expired or another
  account's is `404 session_not_found`. The caller's own session is `409 current_session`:
  ending the session you are using is signing out, which already exists.
- `DELETE /me/sessions` → 204, deletes every session of the account except the caller's.

**AM-8 The browser names the browser.** The API returns the raw user agent. A pure helper,
`frontend/src/lib/user-agent.ts`, turns it into "Chrome on macOS" (browser family and OS
family, no versions), with "Unknown browser" for null or unrecognised input. No dependency is
added for this. The raw string is the row's `title` attribute.

**AM-9 The section.** One row per session: the label from AM-8, the IP, "Signed in <date>",
"Last active <date>", and a "This device" badge on the caller's own. Every other row has a
Sign out button. A "Sign out everywhere else" button shows only when there is at least one
other session, and asks through the confirm dialog. Both mutations invalidate the list query.
The section says once that the IP is where the session signed in, not where it is now.

### Data export

**AM-10 `POST /me/export`, password-confirmed.** Body `{current_password}`, `require_csrf`,
`Depends(rate_limit("export"))` on a new `export` bucket (`RATE_LIMIT_EXPORT`, default
`3/0.0033`: three at once, then one per five minutes; confirm the string's meaning against
`app/rate_limit.py`). A wrong password is `401 invalid_credentials`. Success is `200
application/json` with `Content-Disposition: attachment;
filename="backlotter-export-<YYYY-MM-DD>.json"` and `Cache-Control: no-store`.

A POST although it changes nothing, because a password belongs in a body and a GET would put
the export one link-click away from any page that can make the browser navigate.

**AM-11 What the file holds.** One document, built synchronously by a read-only
`app/services/export_service.py`, typed as Pydantic models so the shape is testable.

```
schema_version: 1
exported_at
account:          id, email, display_name, is_admin, created_at, email_verified_at,
                  entitled_until, purge_after
settings:         digest_cadence, created_at, updated_at          (null if no row exists;
                                                                   the export never creates one)
follows:          [entity_type, entity_id, name, source, created_at]
imports:          [source, status, error, tmdb_username, rows_total, rows_done,
                   follows_created, unmatched, created_at, started_at, finished_at,
                   candidates: [tmdb_id, title, selected]]
notifications:    [event_id, kind, channel, status, created_at, sent_at]
sessions:         [id (public_id), user_agent, ip, created_at, last_seen_at, expires_at]
sign_in_attempts: [attempted_at, ip]            (app.login_attempt rows for the current email)
email_requests:   [purpose, new_email, created_at, expires_at, consumed_at]
invites:          [code, consumed_at]           (invites this account consumed)
```

`follows[].name` comes from `app/entity_names.py` and is null when the entity no longer
resolves. `account.entitled_until` is the raw date here although the UI branches on a boolean
(D-41): this file is the account's own record. (Amended by NEU-3416: `GET /me` carries the date
too, for the settings page to show when a comp ends.)

**AM-12 What it never holds.** No `password_hash`, no `session.id`, no `ical_token` or
`unsubscribe_token`, no `email_token.token`, no `tmdb_auth_request` row (it is nothing but a
credential), no CSRF token, and no `notification.error` (a mail provider's message, not the
reader's data). A test asserts the serialised document contains none of the seeded secret
values.

The UI is a section in Your data: one paragraph on what the file contains, a
current-password field, and a Download button that posts, then saves the response as a file
through a blob URL.

### Deletion

**AM-13 Deletion is a pending state (ADR-0030).** `app.user.purge_after`: `timestamptz`,
nullable, NULL meaning not pending. A new `app/deletion.py` is the only reader of the column,
in the manner of `app/verification.py`: it exports `is_pending_deletion(user)` and
`not_pending_deletion_clause()`. `ACCOUNT_DELETION_GRACE_DAYS` (default 14, minimum 1) is read
once, at the request, to compute the date; the stored date is what holds afterwards.

**AM-14 The request.** `DELETE /me` keeps its verb, path, body (`{password}`) and
`require_csrf`. `account_service.delete_account` becomes `request_deletion`:

1. A wrong password is `401 invalid_credentials`, as today.
2. Set `purge_after = now + grace`.
3. Delete every session of the account.
4. Retire a pending email change (`email_change_service.retire_pending`). Reset and
   verification tokens are left alone, so a reader who has forgotten the password can still
   reset it, sign in and restore.
5. Commit, then send the notice mail (AM-19). A failed send is logged and does not fail the
   request.

It answers `200 {"purge_after": "<ISO timestamp>"}` (was 204) and clears the auth cookies as
logout does.

**AM-15 A pending account cannot sign in.** In `account_service.authenticate`, after the
lockout check and the password check both pass and the address's sign-in attempts are
cleared, a pending account raises `AccountPendingDeletion` carrying the date. `POST
/auth/login` maps it to `409 {"detail": "account_pending_deletion", "purge_after": "..."}`
and sets no cookie. Lockout and a wrong password answer `401 invalid_credentials` exactly as
for any account, so the state is visible only to someone who holds the password.
`resolve_session_user` also returns None for a pending account, in case a session row
survives a race with step 3 of AM-14.

**AM-16 Restore is a second call.** `POST /auth/restore`, body `LoginRequest`,
`Depends(rate_limit("login"))`, no CSRF (it is unauthenticated, like login), sharing login's
lockout and password check through one code path. On a pending account it clears
`purge_after`, opens a session and answers `AuthedUserOut` exactly as login does. On an
account that is not pending it behaves as login, so a double click is harmless. On a purged
account there is no user and it is `401 invalid_credentials`.

**AM-17 What else a pending account can do.** Password reset (request and consume) and email
verification work unchanged and restore nothing. The digest unsubscribe link works. Signup
with the address answers as for any taken address. The access clock keeps running: a restore
does not extend `entitled_until`.

**AM-18 Nothing is delivered while pending.**

- `notify_service`: `Recipient.deliverable` becomes verified and entitled and not pending,
  so the pass writes `suppressed` for a pending account, as it does for the other two cases.
- `digest_sender`: the send-time re-check adds `not_pending_deletion_clause()`.
- `GET /calendar/{token}.ics`: a pending owner is one more way of not having a feed, so
  **404**. The token is unchanged, and the same URL works again after a restore.

The sweep's followed set is not changed: a pending account's follows still count for up to
14 days.

**AM-19 One mail, at the request.** A new template, `mail/templates/account_deletion/`
(`subject.txt`, `body.txt`, `body.html`), built on `reset`'s pattern. Subject: "Your
Backlotter account is scheduled for deletion". It says: the account will be deleted on
<date> (date only, UTC, as every mail renders dates); signing in at `<public_base_url>/login`
before then and choosing Restore keeps it; and if this was not you, sign in, restore, and
change the password. It is sent whether or not the address is verified, as the reset mail is.

**AM-20 The delete UI.** A section in Your data, visually marked as destructive. It says
what happens: signed out everywhere at once, nothing sent from then on, 14 days to change
your mind by signing in, then everything is removed. A Delete account button opens the
confirm dialog with a current-password field. On success the client clears its signed-in
state exactly as logout does (CSRF token, timeline hint, the `["me"]` query, the timeline and
active-import queries; share one function with the logout mutation) and navigates to
`/login` with the returned date in router state, where a notice reads "Your account is
scheduled for deletion on <date>. Sign in before then to keep it."

The "14 days" in that copy comes from one exported frontend constant,
`ACCOUNT_DELETION_GRACE_DAYS = 14`. `AGENTS.md` records that the Coolify setting and this
constant move together.

**AM-21 The login interstitial.** On `409 account_pending_deletion`, `Login.tsx` replaces
its form with a panel: "This account is scheduled for deletion on <date>. Restore it?", with
Restore account and Not now. Restore calls `POST /auth/restore` with the email and password
the form still holds in component state; success continues exactly as a login success, plus
a one-time notice that the deletion was cancelled. Not now returns to the empty form. A
reload during the panel loses the credentials and shows the form again, which is acceptable.
`AuthContext` gains `restore` beside `login`.

**AM-22 The purge task.** `python -m upmovies.pipeline_run purge`, on its own daily Coolify
slot with its own deadman, `HEALTHCHECK_PURGE_URL`. It joins `_NO_MODEL_CALL_MODES` (it makes
no model call and sends no mail) and runs through `_run_tracked_stage` under a new
`ingest.run` kind, `purge`, which needs the kind's check constraint widened by a migration.
The runner follows the pipeline contract: `(session_factory, run_id, …)`, commit per item,
always finalize.

1. For each account with `purge_after <= now()`: delete the `app.login_attempt` rows for its
   email, delete the user (the cascade does the rest), commit. One account failing is logged
   and counted, the rest are still attempted, and the run ends `failed`.
2. Delete every `app.session` row with `expires_at <= now()`.
3. Finalize with a detail line: `purge: <n> accounts, <m> sessions, <k> failed`.

The hour is not load-bearing: pick one clear of the `daily` chain. `user_repo.delete_user` has no
other caller after AM-14, and became `user_repo.purge_if_due` (NEU-2601), which re-checks the
date so a restore that lands mid-run wins.

**AM-23 The admin page shows it.** `AdminUserOut` gains `purge_after: datetime | None`. A
pending row on `/admin/users` shows "Pending deletion, purges <date>" under the email. There
are no new admin actions. Granting or ending access on a pending account still works.

**AM-24 An admin may delete their own account.** No last-admin guard. They have 14 days to
restore, and `ADMIN_TOKEN` is unaffected.

### Legal copy

**AM-25 Privacy §10 points to Settings.** The closing paragraph of §10 in
`frontend/src/content/legal/privacy.md` becomes:

> If you have an account, you can download a copy of your data and delete your account at
> any time from your Settings page. For any other request, contact us at
> privacy@backlotter.com. We will not discriminate against you for exercising these rights.

The "within 30 days" wording in privacy and terms stays as the outer bound and names no
grace period. The page's "Last updated" date moves.

## 6. Milestones and shared contracts

Build order is M1 → M2 → M3 → M4. Each milestone's contracts are the decisions its tickets
must agree on before either side is built.

### M1 — Page and profile

The settings page takes its final shape, and the display name becomes editable. Every later
milestone drops a section into a group that already exists.

**Shared contracts**

- Group headings `h2`, section headings `h3`; new sections in
  `frontend/src/components/settings/`, one file each (AM-1).
- Billing's section goes between Account and Security; nothing is rendered for it (AM-2).
- `PATCH /me` takes `{display_name, current_password}` and answers `AuthedUserOut`; the name
  validates through one type shared with signup (AM-4).

### M2 — Sessions

A reader sees every live session on their account and can end any but their own.

**Shared contracts**

- `app.session.public_id` is the only session identifier any response carries (AM-5).
- `GET /me/sessions` → `{items: [{id, user_agent, ip, created_at, last_seen_at, current}]}`,
  live only, the caller's first (AM-6).
- `DELETE /me/sessions/{id}` → 204 | `404 session_not_found` | `409 current_session`;
  `DELETE /me/sessions` ends all the others (AM-7).
- The API returns the raw user agent; `frontend/src/lib/user-agent.ts` names it (AM-8).

### M3 — Deletion

Deleting an account is a 14-day pending state the owner can restore, ended by a daily purge
(ADR-0030).

**Shared contracts**

- `app.user.purge_after` is the state; `app/deletion.py` is its only reader and exports the
  predicate and the SQL clause every gate uses (AM-13).
- `DELETE /me` keeps its path and body and answers `200 {purge_after}` (AM-14).
- `POST /auth/login` on a pending account with the right password → `409 {detail:
  "account_pending_deletion", purge_after}`; `POST /auth/restore` takes login's body and
  answers as login does (AM-15, AM-16).
- "Not deliverable" has a third cause: notify writes `suppressed`, the digest sender
  re-checks, the iCal feed answers 404 (AM-18).
- The purge is `pipeline_run purge` under `ingest.run` kind `purge`, deadman
  `HEALTHCHECK_PURGE_URL` (AM-22).
- The frontend's "14 days" is one constant that moves with `ACCOUNT_DELETION_GRACE_DAYS`
  (AM-20).
- **Order:** the backend that refuses a pending sign-in, gates delivery and purges ships
  before any UI that can request deletion.

### M4 — Data export and policy

A reader downloads everything the service records about them, and the privacy policy says
both self-serve options exist.

**Shared contracts**

- `POST /me/export` takes `{current_password}`, sits on the `export` bucket, and answers a
  JSON attachment (AM-10).
- The document is `schema_version: 1` with AM-11's sections and never holds a credential
  (AM-12).
- Last, because the file includes `sessions[].id` (M2's `public_id`) and
  `account.purge_after` (M3's column), and the privacy sentence names deletion (M3's UI).

### Ticket map

Created in Linear 2026-11-29. Stories carry the user-facing acceptance; tickets are one PR each.

| Milestone | Story | Ticket | What | Blocked by |
|---|---|---|---|---|
| M1 | NEU-2590 | NEU-2594 | Regroup the settings page (AM-1, AM-2) | none |
| M1 | NEU-2590 | NEU-2597 | Display name: `PATCH /me` and the form (AM-4) | NEU-2594 |
| M2 | NEU-2591 | NEU-2595 | Sessions API (AM-5 to AM-7) | none |
| M2 | NEU-2591 | NEU-2598 | Sessions section (AM-8, AM-9) | NEU-2594, NEU-2595 |
| M3 | NEU-2592 | NEU-2596 | Pending deletion: request, refusal, restore (AM-13 to AM-17, AM-24) | none |
| M3 | NEU-2592 | NEU-2599 | Notice mail (AM-19) | NEU-2596 |
| M3 | NEU-2592 | NEU-2600 | Delivery gates (AM-18) | NEU-2596 |
| M3 | NEU-2592 | NEU-2601 | Purge task (AM-22) | NEU-2596 |
| M3 | NEU-2592 | NEU-2604 | Delete section and login restore step (AM-20, AM-21) | NEU-2594, NEU-2596, NEU-2599, NEU-2600, NEU-2601 |
| M3 | NEU-2592 | NEU-2602 | Admin page marker (AM-23) | NEU-2596 |
| M4 | NEU-2593 | NEU-2603 | Export endpoint (AM-10 to AM-12) | NEU-2595, NEU-2596 |
| M4 | NEU-2593 | NEU-2605 | Export section and privacy §10 (AM-10, AM-25) | NEU-2594, NEU-2603, NEU-2604 |

## 7. Prerequisites and deploy notes

- **A new Coolify slot and Uptime Kuma monitor**, added by hand as `providers`, `notify` and
  the two `digest` slots were: `python -m upmovies.pipeline_run purge`, daily, with
  `HEALTHCHECK_PURGE_URL` set to the monitor's push URL. **Until the slot exists nothing is
  ever purged**, and no check anywhere notices: the deadman that would is the one not yet
  created. The purge ticket is not finished until the slot has run once in production.
- **Deploy order for deletion.** The backend that refuses a pending sign-in (AM-15) and the
  delivery gates (AM-18) ship before any UI can put an account into the state. Until the
  frontend's delete section ships, nothing calls `DELETE /me`, so the backend half is inert.
- **New settings**, each seeded in `docker-compose.prod.yml` and listed in `.env.example`:
  `ACCOUNT_DELETION_GRACE_DAYS`, `HEALTHCHECK_PURGE_URL`, `RATE_LIMIT_EXPORT`. Coolify shadows
  compose fallbacks, so after the first deploy a change is made in the Coolify UI.
- **Three migrations**, each its own Alembic revision in the ticket that needs it:
  `app.session.public_id`, `app.user.purge_after`, and the widened `ingest.run.kind` check.
  `tests/integration/test_migrations.py` holds each to the model.
- **Docs that list the scheduled modes** change with the purge task: `AGENTS.md` → *Coolify
  scheduled tasks*, and `CLAUDE.md` → *Architecture* (the `pipeline_run` mode list).

## 8. Open items (not blocking)

- **Billing and deletion.** What a deletion request does to a live subscription, and whether
  a restore reinstates it, is for *bl: Subscription & Billing* to decide (ADR-0030).
- **Session ids at rest.** Stored unhashed. Hashing them is a hardening change that would
  invalidate every live session; not part of this project.
- **Password-confirmed routes are not rate-limited.** `POST /auth/password`, and now `PATCH
  /me` and `DELETE /me`, let a caller holding a session guess the password without a bound.
  Worth one ticket in *bl: Maintenance* covering all three.
- **The sweep counts a pending account's follows** for up to 14 days. Accepted (AM-18).
