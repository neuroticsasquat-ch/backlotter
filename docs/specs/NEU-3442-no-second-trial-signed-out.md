# NEU-3442 — A returning buyer who is signed out gets no second trial

**Ticket:** NEU-3442 · **Story:** NEU-3400 · **Project spec:**
`bl-subscription-and-billing-project-spec.md` (SB-4, SB-8; M4) · **Blocks:** NEU-3418 ·
**Blocked by:** nothing · **Builds on:** NEU-3414 (what a completed Checkout does), NEU-3405 (the
terms), NEU-3440 (the consent text and the mails) · **ADR:** 0038 (stands; no ADR is added)

Written by `/personal:planit NEU-3442` on 2026-12-30, from an interview with Tom. Every sentence
under *The wording* was approved in that interview and goes in verbatim. Where this file and the
ticket differ, this file governs. They differ on two things: `/subscribe` gains a line (D-5), and
the terms gain a sentence (D-4) where the ticket asked only that they match the code.

## Problem

An account gets one trial (SB-4), and `/terms` §4 says so. That holds only for a buyer who is
signed in. A visitor's Checkout always carries the trial, because the address is not known until
Stripe has collected it, and completion then gives the trialing subscription to the account that
holds the address, over its ended one.

It can be repeated without limit and without paying: buy, cancel at once, keep the 14 days, and
when the subscription has ended buy again signed out with the same address.

**Evidence.** Read in the code on 2026-12-30, not reproduced. `open_checkout`
(`src/upmovies/billing/billing_service.py:91`) reads the mirror only when `user` is set, so a
visitor gets `trial_days=TRIAL_DAYS`. `_complete_checkout` (same file, line 270) writes the new
subscription onto an ended mirror row whatever its status.
`test_an_account_whose_subscription_ended_gets_no_second_trial`
(`tests/integration/routers/test_billing_sessions.py:174`) covers the signed-in path only.
`test_a_first_subscription_that_ended_unheard_does_not_refuse_the_second`
(`tests/integration/routers/test_billing_checkout_completion.py:448`) asserts today's behaviour:
a trialing second purchase is kept.

## Decisions

**D-1. Completion undoes the purchase.** A completed Checkout whose subscription is in trial,
for an account that has a subscription row whose subscription has ended, is cancelled in Stripe.
A trial has charged nothing, so nothing is refunded. The account's row, access and first
subscription are left as they were, and the new Stripe customer is kept for the purge, as a
duplicate's is.

**D-2. "Has had its trial" means the account has a subscription row,** the rule the signed-in
path already uses (`open_checkout`: `subscription is None`). No new column and no migration.

**D-3. One mail, `subscription_trial_used`,** says what happened and how to subscribe. Its link
is `/login?next=%2Fsubscribe`, so a sign-in lands on `/subscribe`, which then offers no trial and
says "charged today".

**D-4. The terms gain one sentence** after "Each account gets one trial…", stating the
cancellation, as the US-only paragraph states its own.

**D-5. `/subscribe` tells a signed-out visitor to sign in first if they have subscribed
before,** so most returning buyers never enter a card for a purchase that will be cancelled.

**D-6. The check against real Stripe is NEU-3418's,** as NEU-3440's was (its D-9): no Stripe
account exists for backlotter. NEU-3418 gains a step in its test-clock run and a box in its
Definition of done (done with this spec).

Implementation choices made while writing this, not put to Tom:

- **Whether the purchase has a trial is what Stripe says** (`status == "trialing"`), never how
  the session was opened, as in NEU-3440. So the rule also catches the rare signed-in case: a
  session opened with a trial before the account's first subscription, and completed after that
  subscription ended.
- **The cancellation carries a mark,** `cancellation_details.comment`, as a deletion's does
  (`_REFUND_OWED`). If the event fails after the cancel and Stripe sends it again, the
  subscription is then `canceled` and no longer `trialing`: the mark is how the retry knows the
  cancel was this rule's, and returns the same mail without cancelling again. Without it the
  retry would fall into "ended before it reached an account", log an error and send nothing.
- **The check sits after the duplicate check,** which has already read a live mirror again from
  Stripe. A first subscription that ended unheard is therefore seen as ended, and a trialing
  second purchase gets this mail and not the duplicate one.
- **`TRIAL_DAYS` is passed to the mail builder.** `billing_service` imports `billing_mail`, so
  the constant cannot be imported the other way.

## Rejected

- **Ending the trial at completion,** which charges the card at once (the ticket). Checkout and
  the consent the buyer ticked both said nothing is due for 14 days.
- **Accepting the gap and softening the terms.** It leaves the free-forever loop under *Problem*
  open.
- **Asking for the address on `/subscribe` before Checkout opens,** so the trial could be decided
  there. A form of our own, and its answer (trial or none) tells anyone whether an address has
  an account that subscribed.
- **Deciding from the mirror's own `trial_end`.** A new subscription overwrites the row, so the
  column describes only the latest one. Every first subscription has a trial anyway.
- **Matching the card or the name against earlier customers.** Stripe holds them, not us, and a
  second address is out of scope by the ticket.

## The wording

Typography: straight quotes and plain hyphens are as written here.

### The mail, `subscription_trial_used`

Subject:

```text
Your {{ product_name }} account has had its free trial
```

Text part. `Ada` is the display name, `14` is `TRIAL_DAYS`, and the three addresses are
`<site>/login?next=%2Fsubscribe`, `<site>/forgot` and `<site>/support`:

```text
Hi Ada,

We cancelled the Backlotter subscription you just bought. Nothing was charged.

It started with a 14-day free trial, and your account has already had one. Each account gets one trial.

You can still subscribe. Sign in first, then choose a plan. You are charged when you subscribe:

https://backlotter.com/login?next=%2Fsubscribe

If you do not know the password, set a new one here:

https://backlotter.com/forgot

Questions? Reply to this email, or see https://backlotter.com/support.

— Backlotter
```

The HTML part says the same in the layout of `subscription_duplicate`, with the sign-in address
as its button, labelled "Sign in". It goes to the account's address, with `SUPPORT_EMAIL` as
reply-to, like every billing mail.

### `frontend/src/content/legal/terms.md`

1. `**Last updated: <date>**`: the date of the commit, `YYYY-MM-DD`.
2. §4 *Free trial* gains a last sentence:

   > A subscription that starts a second trial on the same account is cancelled, and nothing is charged for it.

### `/subscribe`

A new last bullet in the list under the plans, for a signed-out visitor only (`!user`), after
"You don't need an account first. We email you a link to set a password.":

> Subscribed before? Sign in first. Each account gets one free trial.

"Sign in" links `/login?next=%2Fsubscribe`.

## What changes

**Backend**

- `src/upmovies/billing/billing_service.py`:
  - a constant for the mark, `_TRIAL_USED = "The account has already had its free trial."`;
  - `_undo_purchase` takes an optional `comment` and passes it to `cancel_subscription`;
  - `_complete_checkout`, after the duplicate block and the read of the new subscription: when
    `mirror is not None` (it has ended, or the function would have returned) and the new
    subscription is `trialing`, or is `canceled` with `cancellation_details.comment ==
    _TRIAL_USED`, it calls `_undo_purchase(…, comment=_TRIAL_USED)`, `_keep_for_purge(user,
    mirror, customer_id)`, logs at info and returns `billing_mail.trial_used(…)`. This comes
    before the existing "ended before it reached an account" branch, which is unchanged.
- `src/upmovies/billing/billing_mail.py`: `TRIAL_USED = "subscription_trial_used"` and
  `trial_used(user, *, trial_days, settings)`: `_account_context`, with `login_url` replaced by
  the `/login?next=%2Fsubscribe` address, plus `trial_days`. The module docstring's "four"
  becomes "five".
- `src/upmovies/mail/templates/subscription_trial_used/{subject.txt,body.txt,body.html}`.

No migration, no setting, no route, no gateway change (`cancel_subscription` already takes
`comment`).

**Frontend**

- `frontend/src/content/legal/terms.md`: the sentence and the date.
- `frontend/src/routes/subscribe.tsx`: the bullet.

**Tests**

- `tests/integration/routers/test_billing_checkout_completion.py`:
  - the `Stripe` stub's cancel keeps `cancellation_details[comment]` on the subscription, as
    `test_deletion_billing.py`'s does;
  - new, signed out and with `client_reference_id`: an account with an ended subscription and a
    trialing purchase. `stripe.changes == ["cancel sub_2"]`, no refund, the mirror is still the
    first subscription, `entitled_until` is unchanged, the customers are `(first, ["cus_2"])`,
    and the one mail has the subject above, the account's address, the reply-to, and the
    `/login?next=%2Fsubscribe` link;
  - new: the same event delivered again as `evt_2`, after the cancel, cancels nothing more and
    sends the same mail;
  - new: an account that never subscribed, buying signed out, keeps the trial (today this is
    `test_a_purchase_goes_on_the_account_the_buyer_already_has`; keep it and name the rule in
    its docstring);
  - `test_a_first_subscription_that_ended_unheard_does_not_refuse_the_second`: the purchase is
    made `charged_at_once()`, and a second case with the trialing purchase expects the
    trial-used mail and not the duplicate one;
  - unchanged and still passing: `test_a_new_subscription_takes_the_place_of_an_ended_one` (a
    purchase without a trial replaces an ended subscription) and
    `test_a_purchase_that_ended_before_it_was_heard_of_leaves_its_customer_to_the_purge` (a
    `canceled` purchase without the mark sends no mail).
- `tests/unit/mail/test_templates.py`: `subscription_trial_used` joins the lists the duplicate
  and US-only mails are in, and both parts carry each sentence above and the sign-in address.
- `frontend/src/routes/terms.test.tsx`: the *Free trial* paragraph with its new sentence, and
  the date.
- `frontend/src/routes/subscribe.test.tsx`: signed out, the line is there and "Sign in" links
  `/login?next=%2Fsubscribe`; signed in, it is absent.

**Docs**

- `AGENTS.md` → *Billing* → *A completed Checkout*: "one of five ways"; a row after the
  duplicate one (has an account whose subscription ended, and bought with a trial → cancelled,
  `subscription_trial_used`); the next row then reads "has an account otherwise"; a line that
  the mark is not to be edited by hand.
- `docs/specs/NEU-3405-terms-and-privacy-for-subscriptions.md`: the *Free trial* paragraph in
  *The wording* gains the sentence, the header names NEU-3442 beside NEU-3444, the "One trial
  per account" row of *What the wording rests on* loses its "Not for a signed-out buyer", and
  the first bullet of *Known limits* is removed.
- `docs/specs/NEU-3440-consent-at-purchase.md`: its two mentions of a second trial "today" say
  that NEU-3442 ended it.
- `CONTEXT.md` (**Trial**) and the project spec (SB-4, SB-8): done with this spec.

## Acceptance criteria

Each is checked in one sitting. Nothing here waits on a schedule or on Stripe.

1. A Checkout completed signed out, for an address whose account has an ended subscription,
   gives that account no second trial: the purchase is cancelled, nothing is refunded, and the
   account's subscription row and access are unchanged.
   *`task test -- tests/integration/routers` (one integration file cannot run alone), the new
   test in `test_billing_checkout_completion.py`.*
2. The same holds for a session that named the account. *The same test, parametrized.*
3. A purchase for an address with no account, or with an account that never subscribed, still
   gets the trial; a returning buyer's purchase without a trial still replaces the ended
   subscription. *Existing tests in the same file, unchanged.*
4. The buyer gets one mail, with the subject and sentences above and the
   `/login?next=%2Fsubscribe` address. *The same integration test, and
   `task test -- tests/unit/mail/test_templates.py`.*
5. A second delivery after the cancel cancels nothing and sends the mail. *The retry test.*
6. `/terms` §4 carries the new sentence. *`task fe:test -- src/routes/terms.test.tsx`.*
7. `/subscribe` shows the sign-in line signed out and not signed in.
   *`task fe:test -- src/routes/subscribe.test.tsx`.*
8. The NEU-3405 spec's first known limit is gone, and its wording block matches the page.
   *Read in the diff.*
9. `task format`, then `task test && task lint && task typecheck`, and `task fe:lint &&
   task fe:typecheck && task fe:test`, pass. *The pre-commit hook runs them; paste its summary.*
10. After the merge deploys, the API is up on the new build, which means the template check
    passed with the new template in the image, and the page serves the sentence. *From any
    terminal:*

    ```bash
    curl -s -o /dev/null -w '%{http_code}\n' https://api.backlotter.com/healthz
    curl -s https://backlotter.com/terms | grep -c "starts a second trial"
    ```

    *Prints `200`, then `1` or more.*

## Out of scope

- **Someone who uses a second email address** (the ticket). That is a new account, with its own
  trial. So is an owner who changes the account's address and buys with the old one.
- **Seeing the undo in real Stripe: NEU-3418.** Weighed against doing it now: there is no Stripe
  account to run it against, and creating one is NEU-3418's first step. Its test-clock run gains
  the step: once the cancelled test customer's subscription has ended, buy again signed out with
  the same address, and expect the new subscription `canceled` with nothing charged, the
  account's row unchanged, and the trial-used mail.
- **Deciding the trial before Checkout opens for a visitor.** See *Rejected*.
- No validation ticket: no criterion is slow.

## Known limits

- **The buyer enters a card and is then cancelled.** The `/subscribe` line reduces how often;
  nothing prevents it. `/subscribe/done` tells a signed-out buyer to check their mail, and the
  mail is the explanation.
- **The mail is sent once and not retried** (NEU-3414). A buyer who lost it sees no
  subscription and no charge, and has support to ask.
- **The cancelled purchase's Stripe customer, with its card, stays in Stripe** until the account
  is purged (`other_stripe_customer_ids`), as a duplicate's does.
- **Stripe's own mails are not ours to stop.** If the account sends a cancellation email, the
  buyer gets it beside ours.
- **The mark is compared as a string.** Editing the comment on such a subscription in the
  dashboard, between a failed delivery and its retry, loses the retry's mail.

References: Linear NEU-3442, NEU-3400, NEU-3405, NEU-3414, NEU-3418, NEU-3440; ADR-0038.
