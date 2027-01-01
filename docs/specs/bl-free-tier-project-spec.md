# bl: Free Tier — project spec

**Status:** approved design, 2027-01-01. Milestones and tickets in §8.
This is the project-wide spec that `/personal:implementit` falls back to for any ticket in
*bl: Free Tier* (P-NEU-152). It records the interview held with Tom on 2027-01-01.
**Builds on:** *bl: Subscription & Billing* as built (`bl-subscription-and-billing-project-spec.md`,
SB-1 to SB-25), Consumer Pivot D-37 to D-41 (`bl-consumer-pivot-project-spec.md` §5), the waitlist
spec (`bl-invite-only-signup-and-waitlist-project-spec.md`).
**ADR:** ADR-0039 (a free account comes first, and the subscription upgrades it).
**Glossary:** `CONTEXT.md` → **Free account**, **Locked** (of a feature), **Follow limit**,
**Live follow** / **dormant follow**, **Entitled** (narrowed), **Access state**. Use those terms.
**Supersedes in part:** SB-3, SB-6, SB-7, SB-8, SB-15, the NEU-3442 amendment to SB-4, billing
spec §4's "a free tier or follow cap" and §7's first risk, D-37 and D-41. §2 says what replaces
each.

## 1. Purpose

Access is all or nothing: an account pays, or it can follow nothing. So nobody can try the
product, and the planned promotion sends visitors to film pages where the only offer is paid.
And under pay-first a buyer who mistypes their address at Checkout has paid for an account they
cannot sign in to.

This project makes the account come first. Anyone can open a free account and follow up to 5
things. A subscription upgrades an account that already exists, so Checkout is always started
by a signed-in account with a verified address.

Billing is built and switched off (`BILLING_ENABLED=false`, paused at NEU-3418). This project
ships before it is switched on, so pay-first never goes live and there is no pay-first account
to carry over.

## 2. Decisions

**The free account**

- **FT-1 Every account that is not entitled is a free account.** There is no locked account any
  more. Signup is open to anyone (`SIGNUP_OPEN=true` at launch, §6). *Replaces SB-3, SB-7, D-37.*
- **FT-2 What is free and what is not.**

  | | Free account | Entitled |
  |---|---|---|
  | Follows | up to the follow limit | no limit |
  | My feed (`/me/timeline`), the follows page, My films (`/me/calendar`) | yes, of its live follows | yes |
  | Digest | weekly, or off | daily, weekly or off |
  | Imports (Letterboxd file, TMDB watchlist) | locked | yes |
  | iCal feed | locked | yes |

  The rule to say it by: every on-site view of your live follows is free; more follows, faster
  mail, imports and the calendar feed are the subscription.
- **FT-3 The follow limit is one number, 5, across all four kinds**: `FREE_FOLLOW_LIMIT`
  (default 5, at least 1). A free account may add a follow only while it holds fewer than the
  limit *in total*, dormant ones included. Otherwise `POST /me/follows` answers
  `403 follow_limit_reached`.
- **FT-4 Following needs a verified address, for every account**, entitled or not. Every route
  that makes a follow or changes which are live carries `require_verified()` and answers
  `403 verification_required`: `POST /me/follows`, `PUT /me/follows/{type}/{id}/live`, and the
  import routes. Reading is not gated by it. Production has no unverified account
  (checked 2027-01-01).

**Live and dormant follows**

- **FT-5 Losing access destroys nothing** (D-40, SB-12, unchanged). An account that becomes
  free holding more than the limit keeps every follow. The limit's worth are **live** and the
  rest are **dormant**.
- **FT-6 Which are live is worked out on every read and stored nowhere** (ADR-0039 decision 5).
  `app.follow.live_at` (timestamptz, not null, default `now()`; the migration sets it to
  `created_at`). An entitled account's follows are all live. A free account's live follows are
  its first `FREE_FOLLOW_LIMIT` by `live_at DESC, created_at DESC, entity_type, entity_id`. So
  the latest 5 are live the instant access ends, and all are live the instant it returns, with
  no job and nothing to click.
- **FT-7 The reader can swap.** *Make live* on a dormant follow sets its `live_at` to now, which
  makes the follow that has been live longest dormant. The control names that follow before the
  reader confirms. Unfollowing a live follow makes the next dormant one live, by the same rule.
- **FT-8 A dormant follow delivers nothing**: no card on My feed, no date on My films, no
  decision row, no digest line, no slate line. The follows page still lists it. *Nothing is
  queued for it*, so regaining access sends no catch-up mail. My feed is read fresh, so it then
  shows those follows' cards from the dormant months.
- **FT-9 The system-wide sets read every follow**, live or dormant, free or entitled:
  `followed_people()`, `followed_companies()`, `followed_franchises()`,
  `title_followed_by_any_user_clause()` and everything else in `app/follow_queries.py` that
  takes no `user_id`. They already ignore entitlement, for D-40's reason: what the entity did
  while the follow was dormant must already be recorded when it is live again.

**Delivery**

- **FT-10 A free account is mailed.** The decision pass and the digest stop reading entitlement
  to decide who is deliverable: deliverable is `verified AND not pending deletion`. Both read
  one account's follows through the live-follows builder, so a free account's rows and slate
  come from its live follows only.
- **FT-11 A free account's digest is weekly or off.** A stored `daily` is kept and read as
  `weekly` while the account is free, so it is daily again when the account is entitled again.
  `PATCH /me/settings` refuses `daily` from a free account (`403 entitlement_required`).
- **FT-12 A free account's digest ends with one line offering the subscription**, in the HTML
  and the text part. An entitled account's does not. While `BILLING_ENABLED=false` no digest
  carries it.

**Buying**

- **FT-13 Checkout is started by a signed-in account with a verified address, and by nobody
  else.** `POST /billing/checkout` answers `401` signed out and `403 verification_required`
  unverified, and now checks CSRF. *Replaces SB-6.*
- **FT-14 The account is known from the session alone.** Completion reads
  `client_reference_id` and never the address typed in Checkout. The webhook makes no account
  and sends no set-password link. *Replaces SB-8.*
- **FT-15 One defence stays.** A completed Checkout the webhook cannot tie to an account
  (no `client_reference_id`, or one naming no account) is cancelled, refunded if it charged,
  and logged at `error` so Bugsink reports it. No mail is sent: there is no address to trust.
- **FT-16 The trial is unchanged**: 14 days, card first, one per account, decided when the
  Checkout session is made (SB-4 as first written). The NEU-3442 workaround goes: completion no
  longer cancels a second trial and the `subscription_trial_used` mail is deleted.
- **FT-17 The non-US check stays (SB-9)**, with one difference: the account exists and simply
  stays free. A subscription that had no trial, because the account subscribed before, was
  charged at once, so it is cancelled *and refunded*. The duplicate-subscription check stays
  as it is.

**Getting in**

- **FT-18 A visitor's Follow button goes to signup**, `/signup?next=<this page>`. The signup
  page keeps its link to sign in.
- **FT-19 The return address travels through verification.** `POST /auth/signup` and
  `POST /auth/verify/request` take an optional `next`. It is put in the verification mail's
  link, `/verify?token=…&next=…`, and stored nowhere. After confirming, `/verify` sends the
  reader to `next`, or through `/login?next=…` if that browser is signed out. Only a same-site
  path is accepted (starts with one `/`, no scheme, no `//` anywhere, no backslash, no control
  character or lone surrogate, at most 2048 characters): the backend drops anything else
  (`verification_service.safe_next`), and the frontend checks again with one shared helper that
  `/login`, `/signup` and `/verify` all use. `/login` navigates to `next` unchecked today.
- **FT-20 An unverified account is told to verify wherever it would follow.** The Follow button
  opens a prompt: "Confirm your email to follow", with *Send the link again*. The existing
  verification banner stays.
- **FT-21 Anyone may hold a free account, anywhere.** Signup asks no country. The signup page
  states: the site covers US release dates, and the subscription is sold in the US only.
- **FT-22 An account never verified is purged after 30 days** (`UNVERIFIED_PURGE_DAYS`, default
  30): a step in the daily `purge` job deletes each account with `email_verified_at IS NULL`,
  created more than that long ago, that is not entitled, has no `app.subscription` row and is
  not an admin. It removes what `purge_account` removes. The run's detail counts them.

**Surfaces**

- **FT-23 At the limit the Follow button opens a prompt**, not a disabled state: "You follow 5
  of 5. Subscribe for unlimited follows, or unfollow one first", with the subscribe offer and a
  link to the follows page. A `403 follow_limit_reached` from the API opens the same prompt.
- **FT-24 The follows page shows the count and the dormant follows.** Its heading says
  "3 of 5 free follows" for a free account. Dormant follows are listed under their own
  heading, with one sentence saying they are kept and deliver nothing, the subscribe offer,
  and *Make live* and *Unfollow* on each.
- **FT-25 Where the subscription is offered.** *Replaces SB-15's list.* The at-limit prompt;
  the follows page (beside the count, and above the dormant follows); the import page, which a
  free account sees as a locked feature; the iCal section and the daily option in settings; the
  settings Subscription section, which says "Free account: 3 of 5 follows"; the account menus;
  a dismissible banner above a free account's My feed; and the digest footer (FT-12). The
  banner's dismissal is kept in the browser (`localStorage`) and nowhere else. The home page
  gets nothing else new (NEU-1409 stays cancelled).
- **FT-26 Every offer is the existing `SubscribeOffer`**: *Subscribe* while billing is on, and
  the waitlist control while it is off. So between this project's launch and billing's, a free
  account at its limit can ask to be told when subscriptions open.
- **FT-27 `/subscribe` compares the two**: the free account (5 follows, weekly digest) beside
  the subscription (no limit, daily digest, imports, iCal feed; both plans, the trial, the
  first-charge date of SB-25, US only). A signed-out visitor's buttons are *Start free* and
  one per plan; each goes to `/signup`, a plan button with `next=/subscribe`. An unverified
  account is told to verify first, with the resend control. A verified free account's plan
  buttons open Checkout as now. `/subscribe` is still a 404 while billing is off (SB-16).
- **FT-28 The signup page says what a free account is**: 5 follows, My feed, a weekly digest,
  and FT-21's sentence. It is the only place that says so while billing is off.
- **FT-29 Onboarding.** Sign-in still lands on `/welcome` only for an entitled account that is
  not onboarded (IO-10). A free account that opens `/welcome` sees the import step as a locked
  feature and the people step as it is, and finishing it records nothing:
  `POST /me/onboarding/complete` stays entitled-only and the page does not call it for a free
  account. So an account that later subscribes is sent to `/welcome` once, where the import
  is now open to it.

**The waitlist and the launch**

- **FT-30 The waitlist stays open until billing is on.** Nothing about the launch notice
  changes (SB-17): it is sent at billing go-live, and `WAITLIST_OPEN=false` is set then. Once
  signup is open a signed-out visitor is offered signup wherever the waitlist was offered; the
  `/waitlist` page and `POST /waitlist` still work and nothing links to them. A free account
  joins as itself through `SubscribeOffer`.
- **FT-31 No feature flag.** Tickets merge in dependency order, backend before the frontend
  that uses it. Until launch the only accounts that see any of this are production's 4
  unentitled accounts, which follow nothing. Launch is `SIGNUP_OPEN=true`.
- **FT-32 Billing go-live waits for this project.** NEU-3418 is blocked by the launch ticket,
  and its runbook (`docs/deploy/billing.md`) is rewritten for account-first: Tom's own purchase
  (§5.10 of the billing spec) is made signed in, and is the first live run of FT-13 to FT-15.
- **FT-33 The legal pages get four edits**, with the wording settled on that ticket
  (`planit`): the terms say a free account has a follow limit we may change; "When a
  subscription ends" says follows beyond the limit are kept and stop delivering; the sentence
  about a second trial started signed out is removed; the privacy policy drops any account made
  at purchase and says an unverified account is deleted after 30 days.

## 3. Design

### 3.1 Live follows, in one place

`app/follow_queries.py` gains `live_follows(user_id)`: a subquery over `app.follow` holding the
rows of one account that are live (FT-6). Suggested shape: the account's rows ordered as FT-6
says, with `LIMIT` a scalar subquery that is `NULL` for an entitled account
(`entitled_user_clause()`) and `FREE_FOLLOW_LIMIT` otherwise. Postgres reads `LIMIT NULL` as no
limit. A window function is an acceptable second shape if the planner does better with it.

Every reader of one account's follows takes its rows from it. There are four such sites today,
and they are the only ones (`grep "Follow.user_id" src/upmovies`, 2027-01-01):
`followed_tmdb_ids`, `followed_film_uuids`, `_title_follows(user_id=…)` and `_text_id_source`.
Everything else that asks what an account's follows deliver is built on those: the timeline,
`/me/calendar`, the decision pass, the digest's reach and slate, and the iCal feed.

Left reading the table, all rows: the no-`user_id` builders (FT-9), `follow_repo` (the list,
`get`, `create`, delete), the export, and the two `EXISTS (follow)` terms that only ask whether
an account follows anything (`notify_service.load_recipients`, `digest_sender`'s `with_slate`).

The setting reaches the builder as an argument or a bind, not by importing settings into a
query module: the callers already have `Settings`.

### 3.2 Gates

- `app/verification.py` gains `require_verified()`, a dependency shaped like
  `require_entitled()`: `403 verification_required`.
- `require_entitled()` **leaves** `routers/follows.py`, `routers/timeline.py`,
  `routers/me_calendar.py` and `routers/user_settings.py` (router level). Those routers take
  `get_current_user`.
- `require_entitled()` **stays** on `routers/imports.py`, `routers/imports_tmdb.py`,
  `POST /me/settings/ical-token/rotate` and `POST /me/onboarding/complete` (FT-29). `GET /calendar/{token}.ics` still answers 404 for an
  owner who is not entitled (`public/service.py`, `entitled_user_clause()`).
- `UserSettingsOut.ical_token` is `null` for a free account, so the address is not handed out
  while the feature is locked.
- `follow_service.follow` enforces FT-3 for a new row: it locks the account's row
  (`SELECT … FOR UPDATE` on `app.user`), counts its follows, and raises `FollowLimitReached`
  when the account is not entitled and the count is at the limit. An existing follow is still
  returned untouched. Imports call the same function but are entitled-only, so they never meet
  the limit. If two requests ever did slip past, FT-6 makes the extra follow dormant.

### 3.3 Delivery

- `notify_service.load_recipients` and `digest_sender`'s recipient query: `deliverable` drops
  `entitled_user_clause()` (FT-10). The digest's re-read of the gate drops it too.
- The digest's cadence match becomes the *effective* cadence: `weekly` when the stored value is
  `daily` and the account is not entitled, else the stored value (FT-11). One SQL expression,
  beside `entitled_user_clause()`, used by the recipient query, by `render_digest` (so the
  admin preview agrees) and by `settings_service.update`'s refusal.
- `render_digest` takes whether the account is free and renders FT-12's line, subject to
  `BILLING_ENABLED`.
- The suppressed rows the decision pass wrote for unentitled accounts stop being written for
  them. Unverified and pending-deletion accounts still get them.

### 3.4 Billing

- `routers/billing.py::checkout` depends on `get_current_user`, `require_verified()` and
  `require_csrf`. `billing_service.open_checkout` takes a `User`, never `None`.
- `billing_service._complete_checkout` resolves the account from `client_reference_id` only.
  `_account_of_buyer`'s address path, the account creation, `billing_mail.welcome`,
  `billing_mail.trial_used`, and the second-trial cancellation are deleted. FT-15's defence
  replaces the no-account branch, reusing `_undo_purchase`.
- Deleted with them: the `set_password` and `subscription_trial_used` templates;
  `reset_service.SET_PASSWORD`, `SET_PASSWORD_TTL_DAYS` and `set_password_url`; the
  `set_password` token purpose (a migration deletes any such token and drops it from the
  purpose CHECK, with the same `name=` in the model); the `/set-password` page and route; and
  the signed-out "check your mail" branch of `/subscribe/done`.
- `billing_mail.us_only` is sent to the account and says whether anything was refunded (FT-17).
- The `checkout` rate-limit bucket stays.

### 3.5 Contracts

- `UserOut` (every authed response, `/me` included) gains `follow_limit: int | None`: the
  limit for a free account, `null` for an entitled one. `entitled`, `email_verified` and the
  rest are unchanged.
- `GET /me/follows` gains, per follow, `live: bool` and `live_at`; and beside `items`,
  `limit: int | None` and `next_dormant: {entity_type, entity_id} | None`, the live follow a
  *Make live* would make dormant (null when the account is entitled or holds no more than the
  limit). Still unpaginated (NEU-1451).
- `PUT /me/follows/{entity_type}/{entity_id}/live`: CSRF, `require_verified()`. Sets `live_at`
  to now and answers the follow. `404` for a follow the account does not hold. For an entitled
  account it moves the timestamp and changes nothing anyone sees.
- `POST /me/follows`: `403 verification_required`, `403 follow_limit_reached`.
- `PATCH /me/settings`: `403 entitlement_required` for `daily` from a free account.
- `GET /auth/signup-policy` gains `free_follow_limit: int`, for the signed-out pages.
- `POST /auth/signup` and `POST /auth/verify/request` take `next: str | None` (FT-19).
- `POST /billing/checkout`: `401`, `403 verification_required`, CSRF required.

### 3.6 Frontend

- `FollowAccess` is `"anonymous" | "hinted" | "unverified" | "free" | "ready"`. A cached
  account answers `unverified` when `email_verified` is false, else `ready` when `entitled`,
  else `free`. `locked` is gone as a state, and so are `LockedToggle`, `LOCKED_COPY` and
  `LOCKED_COPY_ON_SALE`. `LockedPanel` stays as the frame for a locked *feature*.
- The timeline hint is written when the account resolves `free` or `ready`, and cleared for
  `anonymous`, `unverified` and logout (ADR-0026 as amended). `hinted` keeps its three
  consumers.
- `free` gets what `ready` gets from the nav, the bottom bar, `TimelineOrFeed`, the calendar
  tabs and the follow cue. `unverified` gets what `anonymous` gets, plus FT-20's prompt.
- Routes: `me/follows` moves out from under `RequireEntitled` (it needs only `RequireAuth`).
  `me/import` stays under it, and `RequireEntitled` renders the locked-feature panel for
  imports with `SubscribeOffer`.
- `FollowButton`, `TitleFollowButton`, `PersonFollowControl`: `anonymous` links to signup
  (FT-18); `unverified` opens FT-20's prompt; `free` at the limit opens FT-23's prompt, by the
  cached follow list's length against `user.follow_limit` and again on the API's refusal.
- `MyFollows` (FT-24), `DigestSection` (daily shown as a locked option for `free`),
  `CalendarSection` / `LockedDeliverySection` (iCal locked for `free`, unchanged in substance),
  `SubscriptionSection` (FT-25), `Welcome` (FT-29), `Signup` (FT-21, FT-28; the invite-only
  text shows only when `invite_required`), `Login` (offers signup when it is open),
  `routes/subscribe.tsx` (FT-27), `Verify` (FT-19), the My feed banner (FT-25).
- One helper, `lib/safe-next.ts`, validates a return address (FT-19).
- Copy that says "access is limited while we build that tier" or "there is nothing to buy" is
  removed wherever it addressed an account. What replaces it is `SubscribeOffer` (FT-26).

### 3.7 Copy

Use these as written. `{n}` is the account's follow count and `{limit}` the follow limit, both
read from the API and never typed into a string.

| Where | Copy |
|---|---|
| Follow prompt, unverified (FT-20) | **Confirm your email to follow.** We sent a link to {email}. Open it and you can follow films, people, studios and franchises. · *Send the link again* |
| Follow prompt, at the limit (FT-23) | **You follow {limit} of {limit}.** A free account follows up to {limit} things. Subscribe for unlimited follows, or unfollow one first. · `SubscribeOffer` · *See what you follow* |
| Follows page heading, free (FT-24) | {n} of {limit} free follows |
| Dormant heading and sentence (FT-24) | **Dormant** · These follows are kept, but a free account gets updates for {limit} at a time. Subscribe and they are all live again. |
| *Make live* confirmation (FT-7) | Make {name} live? {other} will go dormant. |
| My feed banner (FT-25) | You are on a free account: {limit} follows and a weekly digest. A subscription adds unlimited follows, a daily digest, imports and a calendar feed. |
| Digest footer, free (FT-12) | You are on a free account: {limit} follows and a weekly digest. Subscribe for unlimited follows, a daily digest, imports and a calendar feed: {subscribe_url} |
| Settings, Subscription section, free (FT-25) | Free account: {n} of {limit} follows. |
| Settings, daily option, free | Daily is part of the subscription. |
| Import page and `/welcome` import step, free | **Imports are part of the subscription.** Bring your Letterboxd or TMDB watchlist in and follow every film on it at once. |
| Signup page (FT-21, FT-28) | A free account follows up to {limit} films, people, studios or franchises, with your own feed and a weekly digest. Backlotter covers US release dates, and the subscription is sold in the US only. |
| `/subscribe`, free column (FT-27) | **Free** · {limit} follows · Your own feed and calendar · A weekly digest · *Start free* |
| `/subscribe`, subscription column (FT-27) | **Subscription** · Unlimited follows · A daily or weekly digest · Import your Letterboxd or TMDB watchlist · A calendar feed for your calendar app, and the plans, trial, first-charge date and "US only" the page states today |

### 3.8 Docs

`AGENTS.md`: the new settings, the free account's gates, the unverified purge under *The
scheduled jobs*, and *Billing* rewritten for account-first. `docs/deploy/billing.md`: FT-32.
`CLAUDE.md`: the ADR list gains 0039 (done with this spec), and the `purge` job's description
gains the unverified step. ADR-0026 and ADR-0038 carry amendment notes (done with this spec).
The billing and Consumer Pivot project specs get a "superseded in part by ADR-0039" note on
the decisions named at the top of this file.

## 4. Out of scope

- A second paid tier, coupons, gift subscriptions, team plans.
- Selling outside the US (reopens ADR-0038 and ADR-0024), and any country check at signup.
- Changing the price, the plans or the trial.
- A catch-up digest after resubscribing, and a picker for which follow to trade (FT-7 is one
  rule).
- An import for free accounts in any form.
- Product analytics of the funnel (P-NEU-84).
- Promotion itself: social posts (*bl: Automated Social Posts*), search work on entity pages.
- Any change to the launch notice, its button or the waitlist's purge (SB-17).
- A warning mail before the unverified purge: the address was never proved, so there is nobody
  we know we can write to.
- Filtering the sweep or the provider poll by live follows (FT-9).
- **Nothing is deferred to a validation ticket.** No check in §5 needs elapsed time.

## 5. Acceptance and how each is verified

Unit and integration tests use the suite's database and mocked HTTP, as everywhere. Each line
is checkable in one sitting.

1. **Live follows.** For an entitled account every follow is live. For a free account with 7,
   the 5 with the latest `live_at` are live; ties fall to `created_at`, then the key. Setting
   `entitled_until` to the past and back changes the answer with no other write. *Integration
   tests on `live_follows`.*
2. **Every reader agrees.** With 5 live and 2 dormant title follows, and 1 live and 1 dormant
   person follow on a second account: `/me/timeline`, `/me/calendar`, `digest_event_ids`, the
   slate and `follow_last_activity` show the live ones' cards and dates and none of the
   dormant ones'. `followed_people()` still returns the dormant person. *Integration tests, one
   shared fixture (module-scoped: the tests only read it).*
3. **The limit.** A free account's 5th follow is made and its 6th is `403
   follow_limit_reached`; an account holding 7 (2 dormant) is refused too; an entitled account
   is never refused; a repeat of an existing follow is still a 200. *Route tests.*
4. **Verification.** An unverified account's follow, make-live and checkout are each `403
   verification_required`, entitled or not. *Route tests.*
5. **Swap.** *Make live* on a dormant follow makes it live and the longest-live one dormant;
   `next_dormant` named that follow beforehand; unfollowing a live one makes the next dormant
   one live. *Route tests.*
6. **Gates moved.** A free account gets 200 from `/me/follows`, `/me/timeline`, `/me/calendar`
   and `/me/settings`, and `403 entitlement_required` from both import routers, the token
   rotation and a `daily` patch; its `ical_token` is null and its `.ics` address is a 404.
   *Route tests.*
7. **Delivery.** The decision pass queues rows for a verified free account's live follows and
   none for its dormant ones; an unverified account's are `suppressed`. The weekly digest
   mails a free account whose stored cadence is `weekly` or `daily`, the daily digest mails no
   free account, and the free account's mail carries the footer line while an entitled one's
   does not, nor any with billing off. *Integration tests with a frozen clock.*
8. **Checkout.** Signed out is 401; unverified is 403; a verified account's session is made
   with the trial the first time and without it once it has a subscription row; completion
   attaches by `client_reference_id`; a completion naming no account is cancelled, refunded if
   charged, and logged at `error`; a non-US address on an untrialled subscription is refunded.
   No test or code path makes an account from a webhook. *Integration tests on recorded Stripe
   payloads. Weighed against a sandbox run on production: that needs the live keys swapped out
   and back, and Tom's signed-in purchase at go-live runs the same path in trial, where a
   fault costs nothing.*
9. **The return address.** Signup with `next=/film/x` puts it in the mail's link; `//evil`,
   `https://evil` and `/\evil` are dropped by the backend and by `safeNext`; `/verify` lands
   on it when signed in and on `/login?next=…` when not. *Backend and frontend tests.*
10. **The unverified purge.** With a frozen clock: an unverified account 31 days old is
    purged; one 29 days old, a verified one, an entitled one, one with a subscription row and
    an admin are not; the run's detail counts one. *Integration tests. Production has no such
    account, so there is nothing to watch there, and a test with a frozen clock reads the same
    rule the job runs.*
11. **The site.** Each access state renders what §3.6 says: the five states of the follow
    controls, the two prompts, the follows page's count and dormant section, the locked
    features, the banner and its dismissal, `/subscribe`'s three audiences, signup's copy.
    With `billing_enabled` false every offer is the waitlist control. *Frontend tests.*
12. **The migrations.** `live_at` equals `created_at` on every existing row; the purpose CHECK
    matches the model. *`test_migrations.py`, and after deploy one query: no `app.follow` row
    where the two differ that was made before the deploy.*
13. **The hand walk, on production, at launch** (§6): a fresh address signs up from a film
    page, verifies, lands back on the film, follows it, follows four more and meets the prompt
    at the sixth. A test account with a comp and 7 follows has the comp ended on
    `/admin/users` and at once shows 5 live and 2 dormant, then swaps one. `/admin/digest`'s
    preview of that account shows only the live follows. *`render_digest` is the function the
    weekly send uses, and line 7 covers who the send selects, so waiting for a slate day would
    show nothing more.* The footer line is checked in the same preview once billing is on,
    at NEU-3418.

## 6. Manual steps (each on the ticket that needs it)

- **Launch**, after every other ticket is merged: confirm `TURNSTILE_SECRET` is set and
  `RATE_LIMIT_ENABLED` is not `false` on the API; set `SIGNUP_OPEN=true`; leave
  `WAITLIST_OPEN=true` and `BILLING_ENABLED=false`; do §5.13's walk.
- **Billing go-live** is NEU-3418's own checklist, unchanged in order: the test-clock run is
  done; `BILLING_ENABLED=true`; Tom's purchase, now signed in; *Send launch notice*;
  `WAITLIST_OPEN=false`. It stays paused on promotion and the TMDB API upgrade.
- No Stripe dashboard change. No new secret.

## 7. Risks

- **Junk signups.** Turnstile, the `signup` rate-limit bucket (5 per IP, refilling slowly) and
  FT-4 bound what one can cost: nothing until it verifies, then at most 5 entities added to the
  sweep and the provider poll. FT-22 removes the ones that never verify. `SIGNUP_OPEN=false`
  is the rollback, and it leaves existing free accounts as they are.
- **Mail volume grows with accounts.** A free account gets at most one digest a week and only
  when there is something in it. The provider's plan limits are not checked here; watch them
  after launch.
- **`live_follows` sits inside the timeline's and the digest's largest statements.** It adds a
  sort of one account's follows each time it appears. The hook's slowest-tests list and one
  `EXPLAIN ANALYZE` of `/me/timeline` for the 72-follow account, before and after, are the
  check, on the ticket that adds it.
- **A lower limit later** makes follows dormant for existing free accounts (ADR-0039).
- **A reader abroad signs up and cannot upgrade.** Said at signup (FT-21) and on `/subscribe`.

## 8. Milestones and shared contracts

Order: M1 → M2 and M3 → M4. The purge and legal tickets in M4 can start at any time. Stories
NEU-3464 to NEU-3471, tickets NEU-3472 to NEU-3487. No validation ticket.

### M1 — The free account

An account that is not entitled can follow up to the limit, read its feed and its calendar, and
get the weekly digest. Backend only, and it ships alone: the site still shows those accounts as
locked until M3.

- `app.follow.live_at`; `follow_queries.live_follows(user_id)` is the only source of one
  account's follows for anything that delivers. The builders with no `user_id` read every follow.
- `require_verified()` answers `403 verification_required`. `FREE_FOLLOW_LIMIT` (default 5).
- `POST /me/follows` adds `403 verification_required` and `403 follow_limit_reached`.
  `PUT /me/follows/{entity_type}/{entity_id}/live`.
- `GET /me/follows` adds `live` and `live_at` per follow, and `limit` and `next_dormant` beside
  `items`.
- `UserOut.follow_limit` (null when entitled). `GET /auth/signup-policy` adds
  `free_follow_limit`.
- `require_entitled()` leaves the follows, timeline, `me_calendar` and `user_settings` routers,
  and stays on both import routers, the iCal token rotation and `POST /me/onboarding/complete`.
- `PATCH /me/settings` answers `403 entitlement_required` for `daily` from a free account, and
  `ical_token` is null for one.
- Deliverable means verified and not pending deletion. The effective cadence is one SQL
  expression used by the send, the preview and the settings refusal.

| Ticket | What | Blocked by |
|---|---|---|
| NEU-3472 | `live_at` and `live_follows()`: every reader of one account's follows goes through it | — |
| NEU-3476 | Open follows, My feed, My films and settings to free accounts, within the follow limit | NEU-3472 |
| NEU-3478 | Dormant follows on the follows list, and *Make live* | NEU-3476 |
| NEU-3477 | The decision pass and the digest mail free accounts: weekly only, live follows only, with a footer line | NEU-3472 |

Stories: NEU-3464 (the first three), NEU-3465 (NEU-3477).

### M2 — Account-first Checkout

A subscription is bought by an account that already exists.

- `POST /billing/checkout`: a session, a verified address and CSRF; `401`,
  `403 verification_required`.
- Completion resolves the account from `client_reference_id` only. One naming no account is
  cancelled, refunded if it charged, and logged at `error`.
- Gone: the `set_password` token purpose, template, URL helper and page; the
  `subscription_trial_used` mail; the signed-out branch of `/subscribe/done`.

| Ticket | What | Blocked by |
|---|---|---|
| NEU-3479 | Checkout needs a signed-in, verified account, and completion never makes one | NEU-3476 |
| NEU-3482 | Remove `/set-password` and the signed-out branch of `/subscribe/done` | NEU-3479 |

Story: NEU-3466.

### M3 — The site

The site knows a free account, and a visitor opens one from the page they were on. Consumes
M1's and M2's contracts only.

- `FollowAccess` is `"anonymous" | "hinted" | "unverified" | "free" | "ready"`.
- Every offer of the subscription is `SubscribeOffer`.
- `next` on `POST /auth/signup` and `POST /auth/verify/request`, carried in the mail's link and
  stored nowhere. `lib/safe-next.ts` is the one validator.
- The timeline hint is written for `free` and `ready`.
- `me/follows` needs only `RequireAuth`; `me/import` stays under `RequireEntitled`.
- `/welcome` does not call `POST /me/onboarding/complete` for a free account.
- Copy is §3.7's table.

| Ticket | What | Blocked by |
|---|---|---|
| NEU-3473 | `next` travels through signup and the verification link | — |
| NEU-3480 | Signup, login and verify: the return address, the free-account copy and the US note | NEU-3473, NEU-3476 |
| NEU-3481 | Access states: `free` and `unverified` replace `locked` | NEU-3476 |
| NEU-3483 | The at-limit prompt, and the follows page's count and dormant section | NEU-3481, NEU-3478 |
| NEU-3484 | Settings and the offers: daily and iCal locked, the Subscription section, the My feed banner | NEU-3481 |
| NEU-3485 | `/subscribe` compares the free account and the subscription | NEU-3481, NEU-3479 |

Stories: NEU-3467 (the first two), NEU-3468 (the next three), NEU-3469 (NEU-3485).

### M4 — Launch

Open signup is safe to leave running, the documents agree, and signup opens.

- `UNVERIFIED_PURGE_DAYS` (default 30); the purge run's detail counts the accounts removed.
- Launch is `SIGNUP_OPEN=true`, leaving `WAITLIST_OPEN=true` and `BILLING_ENABLED=false`.
- Billing go-live (NEU-3418) is blocked by NEU-3487 and keeps its own order.

| Ticket | What | Blocked by |
|---|---|---|
| NEU-3474 | Purge accounts never verified after 30 days | — |
| NEU-3475 | Terms and privacy for the free account (`planit`: the sentences are not written) | — |
| NEU-3486 | Docs: `AGENTS.md`, the billing runbook for account-first, superseded notes on the older specs | NEU-3477, NEU-3479, NEU-3474 |
| NEU-3487 | Launch: set `SIGNUP_OPEN=true` and walk the free account on production (manual, no code) | NEU-3478, NEU-3477, NEU-3482, NEU-3480, NEU-3483, NEU-3484, NEU-3485, NEU-3474, NEU-3475, NEU-3486 |

Stories: NEU-3470 (the first three), NEU-3471 (NEU-3487).

References: Linear P-NEU-152; ADR-0039, ADR-0026 and ADR-0038 as amended; the billing project
spec; production counts read 2027-01-01 (7 accounts, all verified; 3 comped; 1 waitlist entry).
