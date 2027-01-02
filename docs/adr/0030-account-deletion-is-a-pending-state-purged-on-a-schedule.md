# ADR-0030 — Account deletion is a 14-day pending state, purged on a schedule

**Status:** Accepted 2026-11-29 (bl: Account Management,
`../specs/bl-account-management-project-spec.md`); amended 2026-12-29 (NEU-3412): what becomes of a
subscription

## Context

`DELETE /me` has existed since the auth foundation: it checks the password and deletes the
`app.user` row in the request, and the cascade takes the follows, settings, imports, sessions,
tokens and delivery history with it. Nothing in the frontend ever called it.

Giving it a button makes its two properties matter. It is instant, so a reader who deletes by
mistake, or whose password someone else holds, has lost a follow list that took an import and a
review to build, with no way back. And it is incomplete: the failed sign-in attempts recorded
against the address (`app.login_attempt`, keyed by email rather than by user) survive the
cascade.

The terms and the privacy policy promise removal "within 30 days", so there is room to wait.

## Decision

A deletion request does not delete. It puts the account **pending deletion** for 14 days
(`ACCOUNT_DELETION_GRACE_DAYS`), recorded as the instant after which it may be purged, stored on
the account at the time of the request so the date the reader was told is the date that holds.

While pending:

- every session is dropped and no new one can be opened;
- nothing is delivered: the notify pass writes `suppressed`, and the iCal feed answers 404;
- nothing the account owns is removed, and its address stays taken.

The owner **restores** it by signing in and then confirming. `POST /auth/login` with the right
password answers `409 account_pending_deletion` with the date and sets no session; the login
page asks, and `POST /auth/restore` with the same credentials clears the pending state and
signs in. A wrong password is the ordinary `invalid_credentials`, so the state is visible only
to someone who already holds the password.

A scheduled task, `python -m upmovies.pipeline_run purge`, on its own daily slot with its own
deadman, **purges** every account whose date has passed: the row, its cascade, and the sign-in
attempts against its address. Purging is never done by a request.

One mail is sent when deletion is requested, stating the date and how to keep the account. None
is sent at the purge.

## Alternatives rejected

- **Keep the immediate delete.** Already built and simplest, but irreversible on a single
  password prompt, and the one case a notice mail would exist for (someone else deleted it)
  could not be undone by the time it was read.
- **Signing in restores silently.** No interstitial and no second call, but an owner who signs
  in out of habit, or to check the deletion happened, cancels it without meaning to.
- **A restricted session for the pending state.** Survives a reload mid-decision, but every
  auth dependency and frontend guard would have to learn a third state for a screen shown once.
- **Purge on demand** (at the address's next sign-in or signup). No scheduled task, but an
  account nobody touches again is never removed, which the 30-day promise does not allow.
- **Purge inside the `notify` mode.** No new slot, but a failed purge would fail a mail-decision
  task, or hide behind one.

## Consequences

- `DELETE /me` keeps its verb and path but means "request deletion". The glossary's **pending
  deletion**, **restore** and **purge** name the three things; "delete" alone is the owner's
  request, never the removal.
- A new scheduled slot and Uptime Kuma monitor have to be added by hand in Coolify, as
  `providers`, `notify` and the two `digest` slots were. Until that slot exists nothing is ever
  purged, which is a silent breach of the 30-day promise rather than a visible failure.
- `user_repo.delete_user` stops being reachable from a route. The purge task is its only caller,
  and it became `user_repo.purge_if_due` (NEU-2601; `purge_if` since NEU-3474): the delete
  re-checks the date, so a restore that lands while the purge is running wins.
- The longest an account can outlive its request is 14 days plus one purge interval, so the
  grace period can be raised to about 28 days before the legal copy has to change.
- *bl: Subscription & Billing* inherited a question this ADR did not answer: what a deletion
  request does to a live subscription, and whether a restore reinstates it. The amendment below
  answers it.
- The same task also deletes sessions past `expires_at`, which nothing removed before, so an IP
  is not kept longer than the session it belonged to.

## Amendment, 2026-12-29 (NEU-3412): the subscription

SB-13 of `../specs/bl-subscription-and-billing-project-spec.md`.

- **The request ends the subscription.** It is cancelled in Stripe at once and the unused part of
  the paid period is refunded, in the request and before the account goes pending. Nothing is
  refunded in a trial, or for a period whose charge never went through. The notice mail says what
  was done.
- **If Stripe fails, the request fails** (`502`) and the account is not pending: an account must
  not be on its way out while its owner is still charged. A cancellation that went through before
  the failure stands, and asking again makes the refund it still owes.
- **A restore does not bring the subscription back.** The account returns with whatever comp it
  has. Its `app.subscription` row was kept, so a later Checkout gets no second trial.
- **The purge deletes the account's Stripe customers, then the account.** Each purchase
  made one (NEU-3443; `AGENTS.md`, the purge, has the one case missed). If Stripe refuses one, the
  account is kept and the run fails, because its row is the only record of which customers to
  delete.

Rejected: cancelling at the period's end with no refund. There would be no refund to make, but the
reader would pay for time on an account that delivers nothing while pending and is then purged.
