# bl: Invite-Only Signup & Waitlist — project spec

**Status:** approved design, 2026-11-30. Milestones and tickets in §6.
**Builds on:** the invite requirement and admin invites page (`NEU-1408-admin-invites-page.md`),
the Consumer Pivot project spec's D-18 (Turnstile on signup, invites as the comp path), D-19
(the rate limiter, `NEU-1344-rate-limiter.md`) and D-37 to D-41 (entitlement and the honest
locked state), and the Account Management project spec's AM-11 (data export) and ADR-0030
(purge). Nothing here reopens any of them.
**Repo:** `backlotter` (backend at the root, frontend under `frontend/`)
**Glossary:** `CONTEXT.md` → *Signup and the waitlist*: **Invite-only**, **Waitlist**,
**Launch notice**. Use those terms.
**ADR:** none. See WL-5 for why the one candidate did not earn one.

This document is the project-wide spec that `/personal:implementit` falls back to for any
ticket in the project. It records the outcome of the project-shaping interview held with Tom
on 2026-11-30 (a `/grilling` pass inside `/projectit`): every decision, what already exists,
and the milestone contracts.

---

## 1. Purpose

Signup has required an invite since NEU-1408 (`SIGNUP_OPEN=false` in the deployment). The API
enforces it; the site does not say it. `/signup` renders "Create your BackLotter account" with
the invite code behind an optional disclosure, and a visitor learns the truth from a 403 after
filling in every field and passing the bot check. `/login` says "New here? Sign up". NEU-1408's
D-1408.5 accepted this on purpose: "The frontend cannot see `SIGNUP_OPEN`, so the sentence has
to be true in both states."

This project removes that premise. The API reports its signup policy, the site renders the
**invite-only** state honestly, and a visitor without an invite is offered the one thing they
can do: join a **waitlist** to be sent a **launch notice** when subscriptions open.

## 2. Scope

**In**

- A public signup-policy endpoint, and a `WAITLIST_OPEN` setting beside `SIGNUP_OPEN`.
- `/signup` and `/login` rendering the invite-only state.
- The waitlist: its table, the visitor join (email + Turnstile), the account join and leave,
  the remove link, and attaching a visitor's entry to the account that later holds its address.
- The visitor form on `/signup` and on a new `/waitlist` page, linked from the header account
  menus and `/login`.
- A join control in the shared locked panel and the settings page's locked delivery section.
- `/admin/waitlist`: count, list, delete, mint an invite for an entry's address.
- The waitlist in the data export.
- Privacy policy §1, §2, §3, §7 and §10.

**Out**

- Writing and sending the launch notice, and deleting entries after it is sent. *bl:
  Subscription & Billing* does both (§8).
- Promoting the waitlist or the subscription on the home page. NEU-1409 owns that.
- Any promise of early access. An admin may still invite someone who is on the list (WL-21);
  the form never says so.
- An acknowledgement or confirmation mail on join, a public remove-by-address form, and a CSV
  download.
- A waitlist control beside disabled follow buttons or in the home page's locked-timeline
  panel.

## 3. Goals and acceptance (project level)

- With `SIGNUP_OPEN=false`, a visitor who opens `/signup` without an invite link is told
  signup is invite-only before typing anything, and is never shown the account form until they
  supply a code.
- With `SIGNUP_OPEN=true`, `/signup` and `/login` are exactly what they are today.
- A visitor can join the waitlist with an email address and a passed bot check, from `/signup`
  or `/waitlist`, and receives no mail for doing so.
- A signed-in account without a grant can join and leave the waitlist in one click each, from
  any full-page locked panel and from the settings page.
- A visitor on the waitlist who later signs up with the same address has one entry, and it is
  their account's.
- Opening an entry's remove link removes it, whoever opens it and however many times.
- An admin can see how many people are waiting and who, delete an entry, and mint an invite
  for an entry's address without retyping it.
- With `WAITLIST_OPEN=false`, no join control is rendered and no join is accepted; existing
  entries, leaving and the remove link still work.
- The privacy policy describes the waitlist before the visitor form is reachable.

## 4. What already exists (do not rebuild)

| Thing | Where | Note |
|---|---|---|
| The invite requirement | `config.py` `signup_open` (alias `SIGNUP_OPEN`, default `True`), `routers/auth.py` → `account_service.signup(require_invite=…)` | Raises `InvalidInvite` → `403 invalid_invite` for a missing or bad code. Covered by `tests/integration/routers/test_auth.py`. Unchanged by this project |
| Invites | `app.invite` (`code`, `email_hint` CITEXT, `consumed_at`, `consumed_by_user_id`), `invite_service`, `routers/invites_admin.py` | `POST /admin/invites {email_hint}` mints; `GET /admin/invites` lists. An invite locked to an address refuses any other |
| The invite signup link | `frontend/src/lib/invite-url.ts` `inviteSignupUrl(invite, origin)` | `/signup?invite=<code>&email=<hint>`; `Signup.tsx` reads both |
| The admin invites page | `frontend/src/pages/AdminInvites.tsx` | Mint form, list, per-row Copy with the clipboard fallback (D-1408.4). The copy behaviour is the model for WL-21 |
| The signup page | `frontend/src/pages/Signup.tsx`, route `signup` in the SPA subtree | Client-only. Handles `403 invalid_invite` with and without a typed code |
| Turnstile | Backend: `app/turnstile.py`, `deps.get_turnstile` (503 when unconfigured). Frontend: `components/Turnstile.tsx`, `env.turnstileSiteKey` | A token is single-use; `Signup.tsx` remounts the widget (`key={challenge}`) after a failed submit. `TURNSTILE_SECRET=dev-bypass` verifies without the network |
| Rate limiting | `Depends(rate_limit("<bucket>"))`, `app/rate_limit.py` `BUCKET_SETTINGS`, settings `RATE_LIMIT_<BUCKET>` | Eight buckets today. `digest_unsubscribe` is wide (`300/300`) because mailbox providers POST from a small shared pool |
| The one-click unsubscribe | `routers/digest.py`: `POST` and `GET /digest/unsubscribe/{token}` | Public, token is the credential, both methods write, the GET redirects to the site. The model for WL-13 |
| The locked state | `frontend/src/components/follow/access.tsx`: `useFollowAccess()`, `LockedPanel`, `LOCKED_COPY`; `components/settings/LockedDeliverySection.tsx` | `LockedPanel` is the shared shell of the full-page locked states on `/welcome` and `/me/follows` |
| Anonymous account menus | `components/layout/AccountMenu.tsx` (popover) and `components/layout/HeaderAccount.tsx` `AnonymousMenuRows` (hamburger) | Each holds one row, "Log in". A comment in `AccountMenu` reserves a Sign up item for NEU-1409 |
| The `/me` query | `components/AuthContext.tsx`, query key `["me"]` | Never resolves during the server render (CLAUDE.md → *SSR-safety invariant*) |
| Email change | `email_change_service.confirm` | Moves the account's address in one transaction; WL-11 hooks in here |
| Data export | `export_service.AccountExport`, `build_export` | `schema_version: 1`. Sections are flat fields on the model |
| Purge | `purge_service`, FK cascades from `app.user` | Anything with `ON DELETE CASCADE` to `app.user.id` goes with the account |
| Admin shell | `components/layout/AdminLayout.tsx`, `admin-nav-items.ts`, `RequireAdmin` layout route; backend `require_current_admin` + `require_csrf` | Add a nav line and a route; follow `invites_admin.py` |
| Legal pages | `frontend/src/content/legal/privacy.md`, rendered by `routes/privacy.tsx` | Markdown. "Last updated" is a line in the file |

## 5. Decisions (from the interview)

Decisions marked **(Tom)** were put to Tom and answered; the rest are consequences drawn from
those answers and stated here so a ticket does not have to re-derive them.

### What the waitlist is

**WL-1 A launch notice, nothing else (Tom).** Joining means "email me when subscriptions
open". It is not a queue for invites and promises no early access. No copy anywhere says
"early access", "beta" or "your place in line".

**WL-2 Visitors and locked accounts (Tom).** An anonymous visitor joins with an email address.
A signed-in account without a grant joins as itself, with one click, using its account
address. Both are rows of the same table.

**WL-3 A bare entry, never an account (Tom).** A visitor's join creates a waitlist entry and
nothing else: no `app.user` row, no password, no session. This is what keeps the waitlist from
reopening the path `SIGNUP_OPEN=false` closed.

**WL-4 Email only (Tom).** The visitor form has one field. Nothing else is collected or
stored with the entry: no note, no referrer, no page of origin, no IP, no user agent.

**WL-5 No confirmation and no mail on join (Tom).** The form and a passed Turnstile check are
enough. Joining sends nothing, so the join endpoint cannot be used to send mail to an address
its holder did not type. The page's "You're on the list" is the only acknowledgement.

The rejected alternative was a mailed confirmation link (double opt-in), which the
verification flow could have been bent into. It was rejected for friction and for the mail it
lets a stranger trigger. The cost accepted: typos and other people's addresses can be on the
list, and each will receive one launch notice with a remove link. This is cheap to reverse (a
confirmation step can be added for new entries later), which is why it has no ADR.

**WL-6 Unverified accounts may join.** A locked account joins whether or not its address is
verified. A visitor's address is unverified too, so an account is not held to a higher bar.
This does not touch D-18: verification still gates the digest and alerts.

### The entry

**WL-7 `app.waitlist_entry`.** One table, registered in `upmovies/models.py`:

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` PK | server default `gen_random_uuid()`; the admin API's handle |
| `email` | `CITEXT` NULL, `UNIQUE` | a visitor's address; NULL once an account holds the entry |
| `user_id` | `UUID` NULL, `UNIQUE`, FK `app.user.id` `ON DELETE CASCADE` | the account that holds the entry |
| `remove_token` | `Text` NOT NULL, `UNIQUE` | `secrets.token_urlsafe(32)`, stored as issued, like `app.invite.code` |
| `created_at` | `timestamptz` NOT NULL | server default `now()`; "joined" everywhere |

A `CHECK` named `ck_waitlist_entry_one_holder` requires exactly one of `email` and `user_id`
to be non-null. Name every constraint in the model so `test_migrations.py` can match it.

An entry is either **bare** (`email` set) or **held** (`user_id` set), never both. A held
entry's address is its account's current address, read through the join; nothing is copied,
so an email change needs no sync.

**WL-8 One entry per person.** The invariant: *an address held by an account never has a bare
entry.* Three writes keep it, each in the transaction that already exists there:

- **Visitor join (WL-9).** If an account holds the submitted address, the join ensures that
  account's held entry instead of creating a bare one.
- **Signup (WL-10).** A bare entry for the new account's address becomes held by it.
- **Email change (WL-11).** A bare entry for the new address is absorbed by the account.

An account pending deletion still holds its address (ADR-0030: "the address stays taken"), so
the invariant treats it like any other account.

**WL-9 The visitor join is one answer.** `POST /waitlist`, body `{email, turnstile_token}`
(`EmailStr`; the token validated as `SignupRequest.turnstile_token` is). No session, no CSRF.
Order of checks:

1. `WAITLIST_OPEN` off → `403 waitlist_closed`, before the token is spent.
2. Turnstile: unreachable → `503 turnstile_unavailable`; refused → `403 invalid_turnstile`.
   The same two answers `POST /auth/signup` gives.
3. Otherwise `204`, always: whether the address is new, already on the list, or held by an
   account (WL-8). The response body, status and timing path say nothing about which.

Rate limited by a new bucket `waitlist`, setting `RATE_LIMIT_WAITLIST`, default `5/0.083`,
the same as `signup` and for the same reason.

**WL-10 Signup adopts a bare entry (Tom).** In `account_service.signup`, after the user row
exists and before the commit, a bare entry whose `email` matches the new account's address is
turned into a held one (`user_id` set, `email` nulled). The person is still owed the launch
notice; getting an account does not end the wait. Adoption does not wait for the address to be
verified: with signup invite-only, an account for an address exists because an invite was
handed out for it.

**WL-11 Email change absorbs a bare entry.** In `email_change_service.confirm`, in the same
transaction that moves the address: if a bare entry exists for the new address, then if the
account already has a held entry the bare one is deleted, otherwise it becomes the account's.

**WL-12 The account's own routes.** All three depend on `get_current_user`, never on
entitlement, and the two writes on `require_csrf`:

- `GET /me/waitlist` → `{"joined_at": datetime | null}`.
- `PUT /me/waitlist` → `200`, same body. Idempotent: a second call answers the existing
  `joined_at`. `WAITLIST_OPEN` off → `403 waitlist_closed`.
- `DELETE /me/waitlist` → `204`. Idempotent, and **allowed while the waitlist is closed**:
  leaving is never refused.

The server does not check entitlement on join. Which accounts are *offered* the control is the
frontend's question (WL-19); an entitled account that calls `PUT` gets an entry, and whether
it is mailed is billing's decision (§8). The membership is deliberately not a field on
`AuthedUserOut`: that model is built in four routes from the user row alone, and a lookup in
each would buy one boolean only locked accounts read.

### Removal and retention

**WL-13 The remove link works now (Tom).** Public, no session, no CSRF, the token is the whole
credential:

- `POST /waitlist/remove/{token}` → `204`. The RFC 8058 one-click target for the launch
  notice's `List-Unsubscribe-Post`.
- `GET /waitlist/remove/{token}` → `302` to `{public_base_url}/waitlist?removed=1`.

Both delete the entry, bare or held. Both answer the same for a token that matches nothing:
removal deletes the row, so a second click on a working link *is* an unknown token, and it
must still land on "you're off the list". This differs from `/digest/unsubscribe`, which
404s, because that route flips a setting on a row that survives.

Link scanners that prefetch the GET will remove the entry. That is accepted, more easily than
for the digest: the link only ever appears in the launch notice, which is the one mail the
entry was owed, and the entry is deleted after that send anyway (WL-15).

Rate limited by a new bucket `waitlist_remove`, setting `RATE_LIMIT_WAITLIST_REMOVE`, default
`300/300`, wide for the reason `digest_unsubscribe` is.

**WL-14 Before launch: the inbox and the admin page (Tom).** A visitor who wants off before
any mail exists writes to privacy@backlotter.com and an admin deletes the entry (WL-20). There
is no public remove-by-address form. An account leaves from where it joined (WL-19).

**WL-15 Kept until the launch notice (Tom).** An entry lives until its holder removes it, an
admin deletes it, its account is purged, or the launch notice has been sent; entries are
deleted within 30 days of that send. This project states the rule in the privacy policy
(WL-24) and builds no expiry: the send and the deletion after it are billing's (§8).

### The switches

**WL-16 `WAITLIST_OPEN`, its own switch (Tom).** `config.py` `waitlist_open: bool`, alias
`WAITLIST_OPEN`, default `True`. Independent of `SIGNUP_OPEN`: signup can reopen while the
waitlist stays, and billing can close the waitlist while signup is still invite-only. Off
means: both join routes refuse (`403 waitlist_closed`), no join control renders, and existing
entries, `DELETE /me/waitlist`, the remove link and the admin page are untouched. Seeded in
`docker-compose.prod.yml` (`WAITLIST_OPEN: "${WAITLIST_OPEN:-true}"`) and listed in
`.env.example`. The default is `True` because open is the state every deployment runs in
until billing ships, so nothing has to be set by hand in Coolify.

**WL-17 The signup policy is public.** `GET /auth/signup-policy` →
`{"invite_required": bool, "waitlist_open": bool}`, from `not settings.signup_open` and
`settings.waitlist_open`. No session, no database read. Rate limited by the existing `public`
bucket. It reveals nothing a `POST /auth/signup` would not.

The frontend reads it with one hook, `useSignupPolicy()` (`api/signup-policy.ts`), query key
`["signup-policy"]`, through `apiFetch`, `staleTime` five minutes, `retry: false`. Like
`["me"]` it must never resolve during the server render; everything that reads it is either in
the client-only SPA subtree or in the public header's anonymous menus, whose first client paint
has no policy and so matches the server's. The popover reads it only while open; the
hamburger's rows sit in a `<details>` that stays mounted, so they read it once per full page
load, after hydration (NEU-2631).

The rejected alternative was a build-time `VITE_SIGNUP_OPEN`: a second switch in Workers
Builds that has to match the one in Coolify, and a frontend rebuild to flip what `config.py`
calls a rollback switch.

**When the policy is unknown** (loading or failed), each reader falls back to what it renders
today: `/signup` shows a neutral loading state and then, on failure, today's account form
(the 403 handling in `Signup.tsx` stays as the backstop); `/login` keeps "New here? Sign up";
the menus show no waitlist row. A failed policy read never hides the way in.

### The pages

**WL-18 `/signup` while invite-only (Tom).** `Signup.tsx` gains two states in front of the
form it has; with `invite_required: false` the page is byte-for-byte today's.

- **No code yet** (no `?invite=` in the URL and none entered):
  - `h1`: "BackLotter is invite-only right now"
  - one line: "New accounts need an invite code while we build the subscription."
  - if `waitlist_open`: the waitlist form (WL-19), under "Get one email when subscriptions
    open."
  - a "Have an invite code?" disclosure holding a code field and a Continue button. Continue
    moves to the next state with the code carried over. It does **not** call the API: the code
    is checked when the account form is submitted, exactly as now, so `invite_service.redeem`'s
    one-error-for-three-causes rule is not weakened by a pre-check endpoint.
  - "Already have an account? Log in"
- **Code in hand** (`?invite=` present, or Continue pressed): today's account form under
  today's heading, with the invite code as a visible, labelled, `required` field above the bot
  check instead of behind a disclosure. `?email=` still prefills.

The `403 invalid_invite` handling stays. The branch for "none entered" becomes unreachable in
this state but is still what a visitor sees if the policy read failed.

`/login`'s last line depends on the policy:

- `invite_required: false` or unknown: "New here? Sign up" → `/signup` (today's).
- `invite_required` and `waitlist_open`: "New here? BackLotter is invite-only right now.
  Join the waitlist" → `/waitlist`, then "Have an invite? Create your account" → `/signup`.
- `invite_required` and not `waitlist_open`: "Have an invite? Create your account" →
  `/signup`.

**WL-19 The waitlist's surfaces (Tom).**

*The visitor form* — one component, `components/waitlist/WaitlistForm.tsx`, used on `/signup`
(WL-18) and `/waitlist`:

- an email field, the `<Turnstile>` widget, a "Join the waitlist" button;
- beneath it: "We'll send you one email when subscriptions open, and nothing else. See our
  Privacy Policy." with the last two words linking to `/privacy`;
- on `204`: the form is replaced by "You're on the list. We'll email you once, when
  subscriptions open.";
- errors follow `Signup.tsx`: `403 invalid_turnstile` → "That bot check didn't go through.
  Please try it again."; `403 waitlist_closed` → "The waitlist is closed."; `429` → the
  `retry_after` hint; `503` → "The waitlist is briefly unavailable. Please try again in a few
  minutes."; the widget-unavailable message as on signup. A failed submit remounts the widget.

*`/waitlist`* — a new client-only page in the SPA subtree (`pages/Waitlist.tsx`), `h1` "Get
told when subscriptions open":

- anonymous and `waitlist_open`: the visitor form;
- signed in: the account control below in place of the form;
- `waitlist_open: false`: "The waitlist is closed." and a link to `/login`;
- `?removed=1`: a `role="status"` line above everything, "You're off the waitlist. You won't
  get the email." The form below it is how someone removed by a link scanner gets back on.

Not added to `robots.txt`'s disallow list and not added to the sitemap.

*The menus* — `AccountMenu`'s anonymous popover and `HeaderAccount`'s `AnonymousMenuRows`
each gain a "Join the waitlist" row → `/waitlist`, under "Log in", rendered only when
`waitlist_open` is known to be true. Update `AccountMenu`'s comment: the Sign up item is still
NEU-1409's.

*The account control* — one component, `components/waitlist/WaitlistControl.tsx`, reading
`GET /me/waitlist` (query key `["me", "waitlist"]`):

- not joined and `waitlist_open`: a button, "Tell me when subscriptions open";
- joined: "You're on the list. We'll email {account address} once, when subscriptions open."
  and a "Take me off" button. Rendered whether or not the waitlist is still open;
- not joined and the waitlist closed or unknown: nothing.

It is placed in `LockedPanel`'s shared shell, above the "Browse everything we track" link, so
`/welcome` and `/me/follows` both get it, and in `LockedDeliverySection` above the same link.
Both placements are locked-only by construction. On `/waitlist` it renders for any signed-in
account. Neither button asks for a password or a confirm dialog: both are one click and
undone by the other. While `GET /me/waitlist` is in flight the control renders nothing. A
failed join or leave shows a `role="alert"` line beside the button: "The waitlist is closed."
for `403 waitlist_closed`, otherwise "Something went wrong. Please try again." A success
writes the response into the `["me", "waitlist"]` query, so every placement on the page
agrees.

**WL-20 `/admin/waitlist` (Tom).** A page under `AdminLayout`, nav label "Waitlist" after
"Invites". Backend router `routers/waitlist_admin.py`, `require_current_admin` on the router
and `require_csrf` on the write, as `invites_admin.py`:

- `GET /admin/waitlist?limit=&offset=` → `{"total": int, "items": [WaitlistEntryOut]}`,
  newest first, `limit` default 100 and at most 500.
- `DELETE /admin/waitlist/{id}` → `204`; unknown id → `404 waitlist_entry_not_found`.

`WaitlistEntryOut`: `id`, `email` (the bare address, or the holding account's current one),
`user_id` (null for a bare entry), `joined_at`, `outstanding_invite_code` (the newest
unconsumed invite whose `email_hint` equals the entry's address, else null).

The page shows the total as a sentence ("N people are waiting."), then a table: address,
joined date, "Has an account" or blank, and the row's actions. Delete goes through
`ConfirmDialog`, since it is the one action here that cannot be undone from the page. With
no entries the table is replaced by "Nobody is waiting yet." The page loads the first 100 and
shows a "Show more" button while `total` exceeds the rows shown, each press fetching the next
100 by `offset`.

**WL-21 Mint invite from an entry (Tom).** No new backend route: the row's "Mint invite"
button calls the existing `POST /admin/invites` with the entry's address as `email_hint`, then
shows that row a Copy control for `inviteSignupUrl(...)`, behaving exactly as the Copy on
`/admin/invites` does (D-1408.4, including the clipboard fallback). A row whose
`outstanding_invite_code` is set shows Copy from the start instead of "Mint invite", so a
reload never mints a duplicate. A row that has an account shows neither.

Minting does not remove the entry or mark it. Inviting someone is an admin's choice about one
person, not something the waitlist promised (WL-1), and they are still owed the launch notice.

### The account's data

**WL-22 Export.** `AccountExport` gains `waitlist: ExportWaitlist | None`, where
`ExportWaitlist` is `{joined_at: datetime}`; null when the account has no entry. The remove
token is a credential and is never exported (AM-11's rule). Additive, so `schema_version`
stays `1`.

**WL-23 Purge.** Nothing to build: the FK cascade removes a held entry with its account. A
bare entry belongs to no account and is untouched by the purge task.

### Legal copy

**WL-24 Privacy policy (Tom: drafted here, approved at the Phase 3 gate).** The sentences
below land verbatim in `frontend/src/content/legal/privacy.md`, and "Last updated" becomes the
merge date. The visitor form's ticket is blocked on this one.

- **§1**, a new bullet at the end of *Information you provide*:
  > **Waitlist** — if you join the waitlist without an account, the email address you give
  > us. We collect nothing else with it.
- **§2**, a new bullet before "Respond to your requests and provide support;":
  > Tell you when subscriptions open, if you joined the waitlist;
- **§3**, appended as a second paragraph:
  > If you join the waitlist, we use your address to send you one email when subscriptions
  > open, and for nothing else. That email includes a link that removes your address. Before
  > then, you can ask us to remove it at privacy@backlotter.com, or leave the waitlist
  > yourself if you joined while signed in to an account.
- **§7**, appended as a second paragraph:
  > We keep a waitlist address until you remove it or until we have sent the email announcing
  > that subscriptions are open, and we delete it within 30 days of sending that email.
- **§10**, the sentence "If you have an account, …" gains a successor:
  > If you joined the waitlist without an account, write to privacy@backlotter.com to confirm
  > or remove your address.

  and the GDPR paragraph's "(where required, e.g., the digest)" becomes "(where required,
  e.g., the digest and the waitlist)".

`/admin/invites`' heading sentence ("Signup is invite-only until subscriptions launch. …") is
already true and stays.

## 6. Milestones and shared contracts

Order: M1, then M2. M3 and M4 each depend only on M2's table and can run in either order.
Within a milestone the backend ticket merges and deploys before the frontend ticket that
calls it.

### M1 — Honest signup

The API reports its signup policy and the site renders the invite-only state. Ships on its
own, before any waitlist code exists.

**Shared contracts**

- `GET /auth/signup-policy` → `{"invite_required": bool, "waitlist_open": bool}` (WL-17).
  The `WAITLIST_OPEN` setting and the `waitlist_open` field ship here so the response never
  changes shape; nothing reads the field until M2.
- `useSignupPolicy()`, query key `["signup-policy"]`, is the only frontend reader. Unknown
  policy means "render today's page" everywhere (WL-17).
- `/signup`'s "no code yet" and "code in hand" states (WL-18). In M1 the "no code yet" state
  renders no waitlist form, and `/login`'s invite-only line is only "Have an invite? Create
  your account"; M2 adds the form and the waitlist link.

### M2 — Visitor waitlist

A visitor without an invite can join, and an entry can be removed by its link.

**Shared contracts**

- `app.waitlist_entry` and the bare/held rule (WL-7), and the one-entry-per-person invariant
  (WL-8).
- `POST /waitlist` `{email, turnstile_token}` → `204` always; `403 waitlist_closed`,
  `403 invalid_turnstile`, `503 turnstile_unavailable` (WL-9). Bucket `waitlist`.
- `POST /waitlist/remove/{token}` → `204`; `GET` → `302` to `/waitlist?removed=1`; both
  succeed for an unknown token (WL-13). Bucket `waitlist_remove`.
- `components/waitlist/WaitlistForm.tsx` is the one visitor form, used by `/signup` and
  `/waitlist` (WL-19).
- The privacy policy change (WL-24) merges before the form's frontend ticket.

### M3 — Accounts on the waitlist

A locked account joins and leaves in one click.

**Shared contracts**

- `GET` / `PUT` / `DELETE /me/waitlist`, body `{"joined_at": datetime | null}` (WL-12).
  `DELETE` works while the waitlist is closed.
- Query key `["me", "waitlist"]`; `components/waitlist/WaitlistControl.tsx` is the one
  control, placed in `LockedPanel`, `LockedDeliverySection` and `/waitlist` (WL-19).
- Email change absorbs a bare entry (WL-11); the export gains `waitlist` (WL-22).

### M4 — Admin

An admin can see and work the list.

**Shared contracts**

- `GET /admin/waitlist?limit=&offset=` → `{"total", "items": [WaitlistEntryOut]}`;
  `DELETE /admin/waitlist/{id}` (WL-20).
- `WaitlistEntryOut`: `id`, `email`, `user_id`, `joined_at`, `outstanding_invite_code`.
- Mint invite calls the existing `POST /admin/invites`; no new backend route (WL-21).

### Ticket map

Linear project P-NEU-119. Every work ticket is labelled `repo:backlotter`; none is labelled
`planit`.

| Milestone | Story | Ticket | What | Blocked by |
|---|---|---|---|---|
| M1 | NEU-2621 | NEU-2625 | Signup policy: `GET /auth/signup-policy` and the `WAITLIST_OPEN` setting | — |
| M1 | NEU-2621 | NEU-2626 | `/signup` and `/login` render the invite-only state | NEU-2625 |
| M2 | NEU-2622 | NEU-2627 | Waitlist entries: the table, `POST /waitlist`, signup adopting a visitor's entry | — |
| M2 | NEU-2622 | NEU-2628 | The remove link: `POST` and `GET /waitlist/remove/{token}` | NEU-2627 |
| M2 | NEU-2622 | NEU-2629 | Privacy policy covers the waitlist | — |
| M2 | NEU-2622 | NEU-2630 | Waitlist form on `/signup` and the new `/waitlist` page | NEU-2626, NEU-2627, NEU-2628, NEU-2629 |
| M2 | NEU-2622 | NEU-2631 | "Join the waitlist" in the account menus and on `/login` | NEU-2630 |
| M3 | NEU-2623 | NEU-2632 | `/me/waitlist` routes, email change absorbing an entry, the export section | NEU-2627 |
| M3 | NEU-2623 | NEU-2633 | Waitlist control in the locked panel, settings and `/waitlist` | NEU-2630, NEU-2632 |
| M4 | NEU-2624 | NEU-2634 | `/admin/waitlist` list and delete routes | NEU-2627 |
| M4 | NEU-2624 | NEU-2635 | `/admin/waitlist` page with Mint invite | NEU-2634 |

## 7. Prerequisites and deploy notes

- **Confirm `SIGNUP_OPEN=false` is set in Coolify.** The code default and
  `docker-compose.prod.yml`'s fallback are both `true`; if the variable is missing there,
  signup is open and the policy endpoint will correctly say so. Nothing in this project can
  check it from outside.
- **New settings**, each seeded in `docker-compose.prod.yml` and listed in `.env.example`:
  `WAITLIST_OPEN`, `RATE_LIMIT_WAITLIST`, `RATE_LIMIT_WAITLIST_REMOVE`. Coolify shadows compose
  fallbacks, so after the first deploy a change is made in the Coolify UI. Both buckets are
  added to `BUCKET_SETTINGS`, and the "eight named buckets" in `app/rate_limit.py`'s docstring
  and in the Account Management spec's table becomes ten.
- **One migration**: `app.waitlist_entry`. `tests/integration/test_migrations.py` holds it to
  the model.
- **Deploy order.** Backend before frontend within each milestone, as always: a frontend that
  reads `/auth/signup-policy` before the route exists falls back to today's page (WL-17), so
  the order costs nothing if it slips. The privacy policy change merges before the visitor
  form's frontend ticket.
- **CORS and cookies.** `POST /waitlist` and the remove routes are called without a session;
  they need no CSRF token. `apiFetch` sends `credentials: "include"` regardless, which is
  harmless.
- **Docs.** `CLAUDE.md` → *Cross-cutting patterns* names the rate-limit dependency but not the
  bucket list; no change. `AGENTS.md` gets a line only if it lists settings.

## 8. Open items (not blocking)

- **The launch notice is billing's.** *bl: Subscription & Billing* (NEU-262, NEU-1409) writes
  and sends it. What it inherits from here: read the list as bare `email` plus the holding
  account's address for held entries; put `/waitlist/remove/{token}` in the body and in
  `List-Unsubscribe` with `List-Unsubscribe-Post`; skip accounts pending deletion (ADR-0030:
  nothing is delivered to them); decide whether an entitled account's entry is mailed; delete
  every entry within 30 days of the send (WL-15); set `WAITLIST_OPEN=false`.
- **Replacing the waitlist row with Sign up** in the account menus, and any home-page
  promotion, is NEU-1409's.
- **No expiry if launch never comes.** Entries have no maximum age. If subscriptions slip far
  enough for that to matter, a step in the daily purge task is the place.
- **The policy endpoint is uncached.** One small unauthenticated read per visit to `/signup`,
  `/login`, `/waitlist` or an opened account menu, held for five minutes client-side. If it
  ever shows up in load, a `Cache-Control` header is the fix.
