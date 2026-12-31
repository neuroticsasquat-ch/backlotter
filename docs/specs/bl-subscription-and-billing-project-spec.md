# bl: Subscription & Billing — project spec

**Status:** approved design, 2026-12-28. Milestones and tickets in §8.
This is the project-wide spec that `/personal:implementit` falls back to for any ticket in
*bl: Subscription & Billing* (P-NEU-43). It records the interview held with Tom on 2026-12-28 and
is the output of the NEU-262 spike.
**Builds on:** Consumer Pivot D-37 to D-41 (`bl-consumer-pivot-project-spec.md` §5), the
waitlist spec §8 (`bl-invite-only-signup-and-waitlist-project-spec.md`), ADR-0030 (deletion),
ADR-0024 (US market). Nothing here changes how access is *read*.
**ADR:** ADR-0038 (we sell through Stripe, in the US only).
**Glossary:** `CONTEXT.md` → *Subscription and billing*: **Entitled**, **Subscription**,
**Subscriber**, **Comp**, **Trial**, **Paid period**, **Grace period**. Use those terms.
**Absorbs:** *bl: Commerce Legal & Support Surface* (P-NEU-83). Its scope is milestone M4 here.

## 1. Purpose

Access to subscriber functionality is a date an admin types into `/admin/users`. Nobody can buy
it, the locked panels say "there is nothing to buy", and the waitlist is owed a launch notice.
This project makes Stripe the writer of that date, gives a visitor a way to pay, and tells the
waitlist.

## 2. Decisions

**Selling**

- **SB-1 Stripe, US only** (ADR-0038). Stripe Checkout in subscription mode, the Customer Portal
  and webhooks. No merchant of record.
- **SB-2 One tier, two plans: $4 a month, $40 a year.** The prices are Stripe Price objects,
  named in settings by ID (`STRIPE_PRICE_MONTHLY`, `STRIPE_PRICE_ANNUAL`). Changing a figure is a
  Stripe and copy change, not a code change.
- **SB-3 All-or-nothing.** Everything behind `require_entitled()` and `entitled_user_clause()`
  is paid. The public site stays free. No free tier, no cap, no new gate, no new access state.
- **SB-4 A 14-day trial with the card taken first.** `subscription_data.trial_period_days=14`,
  `payment_method_collection` left at `always`. One trial per account: Checkout for an account
  that has ever had a subscription row is created without the trial. Stripe sends the
  trial-ending reminder (7 days before the end, Dashboard → *Subscriptions and emails*).
  *Amended 2026-12-30 (NEU-3442):* a visitor's Checkout cannot know the account, so it always
  carries the trial. Completion cancels a subscription in trial that lands on an account with a
  subscription row, and the `subscription_trial_used` mail says how to subscribe signed in.
- **SB-5 Refunds: none, except on deletion.** Cancel any time, access to the end of the paid
  period. A refund Tom makes by hand in the Stripe dashboard ends paid access through the webhook.
  *Amended 2026-12-30 (NEU-3405, D-3):* two more exceptions, both made by hand in the dashboard.
  We refund the unused part of the paid period when we end a subscription for any reason but the
  subscriber's breach of the terms, or stop offering the service; and we refund where the law
  requires it.

**Getting in**

- **SB-6 Pay first, account after.** `/subscribe` is public. A signed-out visitor goes straight
  to Checkout, which collects the email and card. The webhook then creates the account and mails
  a set-password link. Opening that link verifies the address.
- **SB-7 Subscribe replaces open signup.** `SIGNUP_OPEN` stays `false`. `/signup` remains the
  invite path, which is how a comped person gets an account. A signed-in account without a
  subscription (invited, or locked) subscribes as itself.
- **SB-8 A known address attaches.** If the Checkout email already has an account, the
  subscription goes on that account and the mail says "your subscription is active, sign in". If
  that account already has a live subscription, the new one is cancelled, refunded if charged,
  and the mail says so. If its subscription has ended and the new one is in trial, the new one
  is cancelled too: the account has had its trial (SB-4, NEU-3442).
- **SB-9 A non-US billing address is turned away after Checkout** (ADR-0038 decision 2):
  `billing_address_collection=required`; on completion the webhook reads
  `customer_details.address.country`, and for anything but `US` cancels the subscription (still
  in trial, so nothing was charged), creates no account, and mails the reason.

**The state**

- **SB-10 Two sources, one derived column.** `app.user.comp_until` holds the admin's date;
  `app.subscription` mirrors Stripe. `app.user.entitled_until` becomes derived: the later of
  `comp_until` and the subscription's `paid_until`, written by one function
  (`entitlement_service.recompute`) and by nothing else. Every reader is untouched.
- **SB-11 What `paid_until` is**, from the mirrored subscription:

  - `trialing`, `active`: the current period's end (on the subscription *item*,
    `items.data[0].current_period_end`), cancelled-at-period-end or not.
  - `past_due`: the first failed charge's time plus 7 days (`BILLING_GRACE_DAYS`). Stripe's
    retry policy is set to 1 week, then *Cancel the subscription*.
  - `canceled`, `unpaid`, `incomplete_expired`, `paused`: the moment the status was seen.
  - A full refund of the latest charge, or a dispute opened on it: now, and the subscription is
    cancelled in Stripe.
- **SB-12 Losing access destroys nothing** (D-40, unchanged).
- **SB-13 Deleting an account cancels at once and refunds the unused part.** The deletion
  request (ADR-0030) cancels the subscription in Stripe with proration and refunds it, and the
  deletion mail says so. A restore returns the account without a subscription and without a
  second trial. The purge deletes every Stripe customer on the account's
  `app.subscription` row, the earlier ones included (NEU-3443).

**Surfaces**

- **SB-14 Management is Stripe's portal.** The settings page gets a Subscription section: the
  plan and one date (trial ends / renews / ends on / payment failed, retrying until), and
  *Manage subscription*, which opens a Customer Portal session. Without a subscription it shows
  *Subscribe*. A comp is shown as "access until <date>".
- **SB-15 `/subscribe` and the existing slots.** `/subscribe` states both plans, the trial and
  "US only", with a button per plan. Every place that offers the waitlist or says there is
  nothing to buy links there instead: the account menus, `/login`, `/signup`'s invite-only text,
  the locked panels (`TimelineOrFeed`, `LockedDeliverySection`, `Welcome`), the settings page,
  the disabled follow buttons' tooltip. The home page gets nothing new (NEU-1409 stays
  cancelled).
- **SB-16 `BILLING_ENABLED`** (default `false`) hides `/subscribe` and every link to it, and
  refuses checkout and portal session creation. The webhook endpoint works either way. It is
  reported by `GET /auth/signup-policy`, beside the signup and waitlist flags. Boot refuses
  `BILLING_ENABLED=true` with a Stripe key, webhook secret or price ID unset
  (`validate_billing_configuration`, with the other boot validations).

**Operations**

- **SB-17 The launch notice is an admin button.** *Send launch notice* on `/admin/waitlist`,
  with a confirm step showing the count. It mails each entry once (`launch_notice_sent_at` on
  the entry, so a retry never double-sends), with `/subscribe` and the remove link in the body
  and in `List-Unsubscribe`/`List-Unsubscribe-Post`. It skips accounts pending deletion and
  entitled accounts. The daily purge deletes every entry within 30 days of the first send (WL-15): on
  its first run after 29 days, since the next would be past the thirtieth (NEU-3407).
  Setting `WAITLIST_OPEN=false` is a manual step beside it.
- **SB-18 A daily reconcile that fails loudly.** A step in the `purge` job re-reads from Stripe
  every subscription the mirror holds as not ended, applies it through the webhook's own
  function, and fails the run if that changed any account's `entitled_until`. The repair stands;
  the failure is the alert. It is skipped when no Stripe key is set.
- **SB-19 Legal and support pages are this project's** (M4): terms for auto-renewal, the trial,
  cancellation, SB-5 and price changes; a privacy update naming Stripe; a support page on a
  monitored address; a 404 route.

**Notices before a charge**

- **SB-20 We send the renewal notice ourselves.** A step in the daily `purge` job, after the
  reconcile, mails each subscriber before a renewal: 30 days before an annual one
  (`RENEWAL_NOTICE_DAYS_ANNUAL`) and 7 days before a monthly one
  (`RENEWAL_NOTICE_DAYS_MONTHLY`). Stripe's renewal email is turned off. Stripe's own email and
  its `invoice.upcoming` event both run on one account-wide lead time, so neither can give the
  two plans different notice.
- **SB-21 The annual notice goes on day 30 exactly.** State laws read 2026-12-28 leave no other
  value: Massachusetts allows no more than 30 days before the cancel-by date, and Illinois,
  Virginia, Delaware, Florida, DC, Vermont and Utah no fewer than 30. If the job missed that day
  the notice is sent late, on the next run, and the run fails so the miss is seen.
- **SB-22 A monthly subscriber also gets the 30-day notice once a year**, before each renewal
  that crosses a 12-month anniversary of the subscription's start. Colorado requires a notice
  25 to 40 days before that renewal, which the 7-day one does not meet. (Added from the law
  check; Tom has not ruled on it.)
- **SB-23 What a notice says:** the product name, that the subscription renews unless cancelled,
  the renewal date (which is also the last day to cancel), the amount and how often, the length
  of the term it renews for, a link that leads to cancelling, the support address, and a link to
  the terms. It is skipped for a subscription set to end, one in its grace period, one in trial
  and an account pending deletion. `app.subscription.renewal_notice_for` holds the period end
  last notified, so no renewal is notified twice.
- **SB-24 The trial reminder stays Stripe's**, 7 days before the first charge. A 14-day trial is
  under every state's trial-notice threshold found except Utah's (any trial, 3 days), which 7
  days meets. Lengthening the trial to 15 days or more brings Illinois and Maryland in.
- **SB-25 `/subscribe` and Checkout state the date of the first charge** as a calendar date, not
  only "14 days" (Massachusetts, 940 CMR 38.05).
- These rules are background from a reading of the statutes, not legal advice. The terms ticket
  carries the rest of what was found: consent wording, the confirmation mail's content, and
  notice of a price change (7 to 30 days).

## 3. Design

**Schema.** `app.user.comp_until` (nullable timestamptz; the migration copies every current
`entitled_until` into it, since every existing value is a comp). `app.subscription`: `user_id`
(unique, cascade), `stripe_customer_id`, `other_stripe_customer_ids` (NEU-3443),
`stripe_subscription_id` (unique), `status`, `plan` (`monthly | annual`), `current_period_end`,
`cancel_at_period_end`, `trial_end`, `past_due_since`, `paid_until`, `started_at`, `unit_amount`, `renewal_notice_for` (the last three
for SB-20 to SB-23), timestamps. `app.stripe_event`: `id` (Stripe's event ID, primary
key), `type`, `received_at`, for deduplication. `app.waitlist_entry.launch_notice_sent_at`. Register the new model module
in `upmovies/models.py`.

**One apply function.** `billing_service.apply_subscription(db, stripe_subscription)` upserts the
mirror from a Stripe subscription object, computes `paid_until` (SB-11) and calls
`entitlement_service.recompute`. The webhook and the reconcile both call it. Stripe does not
order events, so every handler re-fetches the subscription from Stripe by ID and applies that,
never the event's own payload.

**Webhook.** `POST /billing/webhook`: unauthenticated, no CSRF, no rate-limit bucket, the
signature checked against `STRIPE_WEBHOOK_SECRET` on the raw body. An event ID already in
`app.stripe_event` answers 200 and does nothing. Handled: `checkout.session.completed` (SB-6,
SB-8, SB-9), `customer.subscription.created|updated|deleted`, `invoice.paid`,
`invoice.payment_failed` (sets `past_due_since` if unset), `charge.refunded`,
`charge.dispute.created`. Any other type answers 200. A handler failure answers 500 so Stripe
retries (3 days, live mode).

**Sessions.** `POST /billing/checkout` (`{plan}`; signed in or not; a signed-in caller's user ID
goes in `client_reference_id` and its address in `customer_email`; answers the Checkout URL) and
`POST /me/billing/portal` (signed in, **not** behind `require_entitled()`, since a lapsed
subscriber must reach it). `/me` carries a `subscription` object for SB-14. Checkout sets
`automatic_tax`. The checkout route gets its own rate-limit bucket, `checkout`.

**The new account (SB-6).** `password_hash` and `display_name` are not nullable: the webhook
stores a hash of a random secret nobody holds and takes the display name from Stripe's customer
name, else the address's local part. The set-password link is `reset_service`'s token with a
longer life (7 days) and its own mail template; consuming it sets `email_verified_at`. An
address with a bare waitlist entry gets its entry attached, as signup does.

**Admin.** `PUT/DELETE /admin/users/{id}/entitlement` now write `comp_until` and call
`recompute`. `/admin/users` shows the comp date, the subscription status and the derived date.

**Stripe client.** The `stripe` Python package, called through one module
(`upmovies/billing/gateway.py`) so tests mock one seam with respx. The frontend loads no Stripe
script: both Stripe pages are redirects.

**Docs.** `AGENTS.md` gains *Billing* (settings, the Stripe dashboard configuration this design
assumes, the reconcile); `docs/deploy/billing.md` holds the setup and launch runbook; the
project `CLAUDE.md` ADR list gains 0038.

## 4. Out of scope

- A free tier or follow cap, coupons, gift subscriptions, team plans, B2B and data licensing.
- Any sale outside the US (reopens ADR-0038 and ADR-0024).
- Our own cancel, plan-switch or card forms.
- Home-page promotion (NEU-1409, cancelled) and product analytics of the funnel (P-NEU-84).
- A "trial ending" or receipt mail of ours: Stripe sends both. The renewal notice is ours (SB-20).
- Registering for sales tax in any state: a manual step when Stripe Tax reports a threshold.
- **The first real charge and the first real renewal** on Tom's own card. They need 14 days and
  then a month. They are the validation ticket NEU-3419, blocked by the launch ticket NEU-3418.

## 5. Acceptance and how each is verified

Unit and integration tests use recorded Stripe payloads with HTTP mocked; no key exists locally.
Each line below is checkable in one sitting.

1. `recompute` gives the later of comp and paid for: comp only, paid only, both, neither, a paid
   side lowered under a longer comp. *Unit tests.*
2. The migration leaves every account's `entitled_until` unchanged and equal to `comp_until`.
   *`test_migrations.py`, plus one query after deploy: no row where the two differ.*
3. Each status in SB-11 produces the stated `paid_until`; a replayed event ID changes nothing; a
   bad signature is a 400 and writes nothing; events applied out of order end in the same state.
   *Integration tests on the webhook route.*
4. Checkout completion: new address creates one verified-on-link account and one mail; known
   address attaches and creates none; an account with a live subscription has the new one
   cancelled; a non-US address creates nothing and cancels. *Integration tests.*
5. Deletion with a live subscription calls cancel-with-proration and refund; purge deletes the
   customer. *Integration tests against the mocked gateway.*
6. With `BILLING_ENABLED=false`, `/subscribe` is a 404, no link to it renders, and both session
   routes refuse. Boot fails with it `true` and a key unset. *Backend and frontend tests.*
7. The launch notice mails each eligible entry once across two presses, skips the two excluded
   kinds, and the purge removes entries within 30 days of the send. *Integration tests with a frozen
   clock.*
8. The reconcile repairs a mirror row that differs from Stripe and the run ends `failed`; with
   nothing to repair it ends `succeeded`. *Integration tests.*
9. **The lifecycle, in Stripe test mode on production, with a test clock.** One customer is
   advanced through: checkout → trial end and first charge → renewal → a failed renewal (card
   `4000000000000341`) → the 7 days of retries → cancellation. After each step one query on
   `app.user` and `app.subscription` shows the `entitled_until` SB-11 predicts. A second customer
   cancels in the portal and keeps access to the period end; a third is refunded in the dashboard
   and loses it at once. *Weighed against waiting on a real subscription: that takes six weeks and
   cannot fail a charge on demand. The clock tests the same webhook path in an hour.* Stripe sends
   no trial reminder in test mode, so the reminder is confirmed as a dashboard setting, not as a
   received mail.
10. One real purchase by Tom in live mode reaches `trialing`, the account is entitled, and the
    portal opens. *Done by hand at launch; the charge itself is V1's.*

## 6. Manual steps (each on the ticket that needs it)

- Stripe account: activate, create the product and two prices, enable Stripe Tax, set the retry
  policy to 1 week then cancel, enable the hosted trial reminder, turn off Stripe's renewal
  emails (SB-20), enable the Customer Portal (plan switching between the two prices,
  cancellation at period end), add the webhook endpoint.
- Coolify: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, both price IDs, on the API and the
  worker (the worker runs the reconcile and the deletion path's purge).
- Launch order: M4's pages live → test-clock run (§5.9) → `BILLING_ENABLED=true` → Tom's own
  purchase (§5.10) → *Send launch notice* → `WAITLIST_OPEN=false`.

## 7. Risks

- **A webhook-created account for a mistyped address.** The buyer paid and cannot sign in. The
  Stripe receipt goes to the same wrong address. Support is the remedy: an admin changes the
  account's address. Accepted with SB-6.
- **Checkout completes but the webhook is late.** The return page polls `/me` (or, signed out,
  says "check your mail") and never claims access it cannot see.
- **The billing country is what the buyer typed** (ADR-0038).

## 8. Milestones and shared contracts

Order: M1 → M2 → M3; M4 at any time; M5 last. Stories NEU-3394 to NEU-3402, tickets NEU-3403 to
NEU-3420.

### M1 — The state

Comps and paid periods become two sources behind one derived date. Ships alone; no reader sees a
change.

- `app.user.comp_until`; `app.subscription` with the columns in §3.
- `entitlement_service.recompute` is the only writer of `entitled_until`.
- `PUT /admin/users/{id}/entitlement` takes `{comp_until}`; `DELETE` clears it. Admin user rows
  gain `comp_until`, `subscription_status` and `subscription_plan` (the last with NEU-3408).

### M2 — Stripe in

The backend can sell, mirror and end a subscription, behind `BILLING_ENABLED=false`.

- Settings: `BILLING_ENABLED`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`,
  `STRIPE_PRICE_MONTHLY`, `STRIPE_PRICE_ANNUAL`, `BILLING_GRACE_DAYS` (default 7).
- `POST /billing/checkout` takes `{plan: "monthly" | "annual"}` and answers `{url}`.
  `POST /me/billing/portal` answers `{url}`. `POST /billing/webhook`.
- `/me` gains `subscription`: `null`, or `{status, plan, current_period_end,
  cancel_at_period_end, trial_end, grace_until}`. It also gains `entitled_until` (added by
  NEU-3416), which SB-14 needs to show a comp's end.
- `GET /auth/signup-policy` gains `billing_enabled`.
- Checkout returns to `/subscribe/done` on success and `/subscribe` on cancel.
- Every Stripe call goes through `upmovies/billing/gateway.py`. The webhook and the reconcile
  share `billing_service.apply_subscription`.

### M3 — The site

`/subscribe`, `/subscribe/done`, the settings Subscription section, and every waitlist or
"nothing to buy" slot. It consumes M2's contracts only and renders none of it while
`billing_enabled` is false. `/subscribe` is a public SSR route; the session calls are client-side
through `apiFetch`.

### M4 — Legal and support

Terms, privacy, a support page and a 404 route.

- `/support` is a new public route. The address is one setting, `SUPPORT_EMAIL`, also the
  reply-to of the billing mails.
- The terms state SB-4 and SB-5 as decided. Their wording, the mailbox and the 404 page's
  content are not decided here: those tickets carry `planit`. The terms' and the privacy
  policy's wording is settled in `NEU-3405-terms-and-privacy-for-subscriptions.md`, which also
  fixes a price change's notice at 30 days by email. Consent at purchase (a terms sentence on
  `/subscribe`, a required checkbox in Checkout whose text is the renewal clause, and the
  **purchase confirmation** in the two mails after a purchase) is settled in
  `NEU-3440-consent-at-purchase.md`. The
  mailbox (`support@backlotter.com`), the page's copy and the 404 page are settled in
  `NEU-3406-support-page-and-404-route.md`, which also makes `SUPPORT_EMAIL` required with
  `BILLING_ENABLED=true`. The second trial a signed-out returning buyer could get is ended
  by `NEU-3442-no-second-trial-signed-out.md`, which adds a sentence to the terms.

### M5 — Launch

The launch notice, the runbook, the test-clock run and go-live.

- `POST /admin/waitlist/launch-notice` answers `{sent, skipped, failed}`, and `404
  billing_disabled` while `BILLING_ENABLED=false`; `app.waitlist_entry.launch_notice_sent_at`.
  `failed` entries are still owed the mail, and another press tries them again (NEU-3407).
- Launch order as §6. The first real charge and renewal are the validation ticket's.

References: Linear NEU-262, P-NEU-43, P-NEU-83; ADR-0038; Stripe docs read 2026-12-28 (Checkout
sessions, trials, Smart Retries, subscription webhooks, test clocks, the Subscription object).
