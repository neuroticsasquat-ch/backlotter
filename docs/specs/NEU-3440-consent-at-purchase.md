# NEU-3440 — Consent at purchase

**Ticket:** NEU-3440 · **Story:** NEU-3400 · **Project spec:**
`bl-subscription-and-billing-project-spec.md` (SB-4, SB-6, SB-8, SB-23, SB-25; M4) ·
**Blocks:** NEU-3418 · **Blocked by:** nothing · **Builds on:** NEU-3405 (the pages a buyer
agrees to), NEU-3414 (the mails a completed Checkout sends) · **ADR:** 0038 (stands; no ADR is
added)

Written by `/personal:planit NEU-3440` on 2026-12-30, from an interview with Tom. Every sentence
under *The wording* was approved in that interview and goes in verbatim. Where this file and the
ticket differ, this file governs. They differ on one thing: the ticket's fourth box, the checkbox
seen in Stripe, and its dashboard step are NEU-3418's (D-9).

None of this is legal advice. The legal reading behind it is Tom's comment of 2026-12-28 on
NEU-3405.

## Problem

A buyer never agrees to the terms. `/subscribe` links neither `/terms` nor `/privacy`, the
Checkout session asks for no consent, and the mail after a purchase says nothing of the price,
the renewal or how to cancel, so the buyer has no confirmation to keep.

US auto-renewal law asks for all three: consent to the renewal terms next to where they are
stated, and a confirmation the buyer can keep, with the terms, the cancellation policy and how to
cancel before a trial converts (ROSCA, 15 U.S.C. §8403; California). Vermont asks for a separate
opt-in to the renewal clause, in bold, for a term of a year or more.

**Evidence.** `frontend/src/routes/subscribe.tsx` has no link to `/terms`.
`create_checkout_session` (`src/upmovies/billing/gateway.py`) sends no `consent_collection`.
`src/upmovies/mail/templates/set_password/body.txt` and `subscription_active/body.txt` name no
price, date or way to cancel.

## Decisions

**D-1. Checkout has a required checkbox.** `consent_collection.terms_of_service = "required"`.
Stripe then sets `consent.terms_of_service = "accepted"` on the session, which is the express
consent the statutes ask for. It costs the buyer one tick.

**D-2. The checkbox says our own text, on both plans, with the renewal clause in bold.** The
tick itself agrees to the renewal, so it is Vermont's separate opt-in on the annual plan, and
pressing *Subscribe* accepts the rest. One code path for both plans. The text names the period
and no price: it says "the price shown here", so the figure stays in Stripe and in
`frontend/src/lib/subscription.ts` (SB-2).

**D-3. Four variants of that text:** monthly or annual, with a trial or without. The wording is
below.

**D-4. We keep no record of the consent.** Stripe's session is the record, beside the payment.
No column, no migration, and nothing read at `checkout.session.completed`: with the checkbox
required, Stripe completes no session without it.

**D-5. `/subscribe` says it once, directly under the two plan cards,** above the bullets about
the trial, renewal and US only.

**D-6. The purchase confirmation is one shared partial,** included by both mails' text and HTML
bodies and fed by one context builder. Each purchase still ends in exactly one mail.

**D-7. The fallback for someone who cannot sign in is "reply to this email",** not the support
address by name. The reply-to of every billing mail is `SUPPORT_EMAIL` when it is set, so the
block needs no setting of its own and renders while billing is off, which is when the test-clock
run happens.

**D-8. Both subjects stay.** The first thing the `set_password` mail asks for is still the
password, and its body opens "Thank you for subscribing".

**D-9. The check against real Stripe is NEU-3418's.** No Stripe account exists for backlotter
(asked 2026-12-30), and `/subscribe`, the checkout route and both mails are unreachable in
production while `BILLING_ENABLED=false`. So this ticket's criteria are its automated tests, and
NEU-3418 gains the dashboard step and the boxes on its first test checkout. See *Out of scope*.

**D-10. One glossary term, no ADR.** `CONTEXT.md` gains **Purchase confirmation** (done with
this spec). The checkbox is one request parameter and easy to change, so no ADR.

Implementation choices made while writing this, not put to Tom:

- **The checkbox text is built in `billing_service`,** not in the gateway, which holds no policy
  and no copy. The gateway takes it as a required argument and always sends
  `consent_collection`.
- **A subscription with no price raises `ValueError`** from the context builder, as
  `billing_mail.renewal` does. It cannot happen for a flat Stripe Price. If it did, the webhook
  would answer 500 and Stripe would retry, which is loud; a confirmation without its price would
  be silent.
- **Whether there is a trial is read from the mirror** (`status == "trialing"`), never from how
  the session was opened. A signed-out returning buyer got a trial when this was written
  (NEU-3442 ended that), and the mail must say what Stripe will do.

## Rejected

- **A sentence above the *Subscribe* button and no checkbox** (`custom_text.submit`). No extra
  step, but consent is by conduct, nothing is recorded, and there is no separate opt-in.
- **Nothing in Checkout.** The price and trial are restated there, where nothing would mention
  the terms.
- **Stripe's default checkbox sentence.** The docs do not say what it is, and it would agree to
  the terms only, not to the renewal.
- **Our text on the annual plan only.** Two paths, and the monthly buyer ticks a sentence we
  have not read.
- **A price in the checkbox text.** A third place to change when a price changes.
- **A `terms_accepted_at` column.** A migration, and `/privacy` lists every column of
  `app.subscription` (NEU-3405 D-11), for a fact Stripe already holds.
- **The block written out in all four body files.** Four copies of legally required wording.
- **A separate confirmation mail.** Two mails per purchase, a change to the webhook's
  one-mail-per-event path, and the project spec (§4) rules out a receipt mail of ours.
- **Naming `support@backlotter.com` in the block.** With `SUPPORT_EMAIL` empty the builder would
  have to raise, and that fails the purchase's webhook.

## The wording

Typography: straight quotes and plain hyphens are as written here.

### `/subscribe`

One paragraph, small and muted like the bullets, between the plan grid and the error messages:

> By subscribing you agree to our Terms of Service and Privacy Policy.

"Terms of Service" links `/terms` and "Privacy Policy" links `/privacy`. It is shown with or
without a trial and signed in or out. It is not on the *You're subscribed* view.

### The Checkout checkbox

Sent as `custom_text.terms_of_service_acceptance.message`. `<period>` is `month` or `year`,
`<site>` is `PUBLIC_BASE_URL` without a trailing slash, and `14` is `TRIAL_DAYS`.

With a trial:

```text
**I agree that my subscription renews automatically: when the 14-day free trial ends, and then every <period>, my card is charged the price shown here, until I cancel.** I agree to the [Terms of Service](<site>/terms) and [Privacy Policy](<site>/privacy).
```

Without a trial:

```text
**I agree that my subscription renews automatically: every <period> my card is charged the price shown here, until I cancel.** I agree to the [Terms of Service](<site>/terms) and [Privacy Policy](<site>/privacy).
```

The longest is under 300 characters; Stripe's limit is 1200 (the ticket, from the API reference).

### The purchase confirmation

In `set_password` and `subscription_active`, after the part about signing in and before
"Questions? Reply to this email". The text part, for an annual subscription in its trial:

```text
Your subscription

Plan: Annual, $40.00 a year, plus any sales tax.
Free trial: your first charge is on Wednesday, January 13, 2027. Cancel before 3:05 PM Eastern time that day and you are charged nothing.
Renewal: your subscription renews automatically. Every year we charge your card for the next year, until you cancel.
To cancel: open Settings and choose Manage subscription: https://backlotter.com/me/settings
If you cannot sign in, reply to this email and we will cancel it for you.
Terms: https://backlotter.com/terms
```

Without a trial, the second line is:

```text
First charge: we charged your card when you subscribed. The next charge is on Thursday, December 30, 2027.
```

- The plan's name is `Monthly` or `Annual`; the period is `month` or `year` in all three places.
- The price is the mirror's `unit_amount`, as `$4.00` or `$40.00`.
- The first-charge date and time are the mirror's `trial_end`, and the next-charge date its
  `current_period_end`, both in New York (`RENEWAL_ZONE`), spelled by `day_heading` and
  `_clock_time` as the renewal notice spells them.
- The HTML part says the same, with "Your subscription" as a heading, each label in bold, and
  the settings and terms addresses as links that show the address.

The ticket's six items, and where each is: the plan and its price and how often (*Plan*); that
it renews until cancelled (*Renewal*); the date of the first charge when there is a trial (*Free
trial*); how to cancel (*To cancel*, and the line after it); the link to `/terms` (*Terms*).

## What changes

**Frontend**

- `frontend/src/routes/subscribe.tsx`: the paragraph (D-5).
- `frontend/src/routes/subscribe.test.tsx`: the sentence is there with both links, and is absent
  from the *You're subscribed* view.

**Backend**

- `src/upmovies/billing/gateway.py`: `create_checkout_session` gains a required keyword,
  `terms_acceptance: str`, and always sends `consent_collection.terms_of_service = "required"`
  and `custom_text.terms_of_service_acceptance.message`. Nothing else about the session changes:
  `payment_method_reuse_agreement` stays Stripe's default.
- `src/upmovies/billing/billing_service.py`:
  - `open_checkout` builds the text for the plan and for whether the session has a trial, and
    passes it.
  - `_complete_checkout` builds the `welcome` or `active` mail after `_write_mirror`, from the
    mirror. Today it builds it before, when the mirror holds nothing.
- `src/upmovies/billing/billing_mail.py`: `welcome` and `active` take the subscription. One
  builder adds the block's context to both: `plan_name`, `amount`, `period`, `trial`,
  `first_charge_date` and `first_charge_time` (trial) or `next_charge_date` (no trial),
  `settings_url`, `terms_url`. `duplicate` and `us_only` are unchanged: those purchases were
  undone.
- `src/upmovies/mail/templates/_subscription_summary.txt` and `_subscription_summary.html`: the
  partial, as files at the template root. A directory there would be listed as a template.
- `src/upmovies/mail/templates/set_password/body.{txt,html}` and
  `subscription_active/body.{txt,html}`: each includes its partial.
- `src/upmovies/mail/templates.py`: `validate_templates` also reports a missing partial, so a
  build that left one out fails at boot and not at the first purchase.

**Tests**

- `tests/unit/billing/test_gateway.py`: `CHECKOUT_FIELDS` gains the two fields. The tests there
  compare the whole request body.
- `tests/integration/routers/test_billing_sessions.py`: the exact text Stripe is sent, for each
  of the four variants: a visitor on each plan (trial), and an account whose subscription ended
  on each plan (no trial).
- `tests/unit/mail/test_templates.py`: both mails, both parts, with and without a trial, carry
  the six items; the mail without a trial has no "Free trial" line and the one with has no
  "we charged your card"; a missing partial is reported by `validate_templates`.
- `tests/integration/routers/test_billing_checkout_completion.py`: the mail to a new address and
  the mail to a known one carry the block with the stubbed subscription's plan, price and dates;
  a subscription sold without a trial gets the "we charged your card" line; a `trial_end` in the
  evening in New York is spelled as that day and not UTC's.

**Docs**

- `AGENTS.md` → *Billing*: under *A completed Checkout*, that both account mails carry the
  purchase confirmation and where it is written; a new point that every Checkout session
  requires the terms checkbox, that its text is `billing_service`'s, and that Stripe refuses
  every session while the account's public details have no terms of service URL.
- `CONTEXT.md` and the project spec's M4 paragraph: done with this spec.

No migration, no setting, no route, no change to `/terms` or `/privacy`.

## Acceptance criteria

Each is checked in one sitting. Nothing here waits on a schedule or on Stripe.

1. `/subscribe` shows the sentence under the plan cards, with "Terms of Service" linking
   `/terms` and "Privacy Policy" linking `/privacy`. *`task fe:test --
   src/routes/subscribe.test.tsx`.*
2. Every Checkout request carries `consent_collection[terms_of_service]=required` and the
   message it was given. *`tests/unit/billing/test_gateway.py`, by whole-body equality.*
3. The message is, to the character, the variant under *The wording* for the plan and for
   whether the session has a trial. *`test_billing_sessions.py`, four cases.*
4. The `set_password` and `subscription_active` mails each contain the six items, in the text
   part and the HTML part, with the trial line or the charged line and never both.
   *`tests/unit/mail/test_templates.py`.*
5. A completed Checkout's mail states the plan, price and dates of the subscription Stripe
   returned, on New York's calendar. *`test_billing_checkout_completion.py`.*
6. Boot reports a missing partial. *`tests/unit/mail/test_templates.py`.*
7. `task format`, then `task test && task lint && task typecheck`, and `task fe:lint &&
   task fe:typecheck && task fe:test`, pass. *The pre-commit hook runs them; paste its summary.*
8. After the merge deploys, the API is up on the new build, which means the template check
   passed with the partials in the image. *From any terminal:*

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://api.backlotter.com/healthz
   ```

   *Prints `200`.*

## Out of scope

- **Seeing the checkbox in Stripe, and the dashboard setting it needs: NEU-3418.** Weighed
  against doing it now: one `curl` to a Stripe sandbox with these parameters would show the page
  today and needs none of our code, but there is no Stripe account to run it against, and
  creating the one backlotter sells through is NEU-3418's first step. NEU-3418 therefore gains:
  - the dashboard step: the terms of service URL (`https://backlotter.com/terms`) and privacy
    policy URL (`https://backlotter.com/privacy`) in the account's public details, wherever the
    test-clock run happens and again in live mode;
  - two boxes on its first test checkout: the checkbox shows the renewal sentence in bold with
    both links working, and the session cannot be paid with the box unticked;
  - a line for the test-clock run: the first checkout's mail carries the purchase confirmation,
    and its first-charge date is the trial end Stripe shows.
- **The wording of `/terms` and `/privacy`:** NEU-3405, shipped.
- **A second trial for a signed-out returning buyer:** ended by NEU-3442. Until
  then, this ticket's mail told that buyer the truth about the trial they got.
- **Making `/subscribe`'s own renewal bullet bold or more prominent.** Not asked for here; the
  bold renewal clause a buyer must act on is the checkbox's.
- No validation ticket: no criterion is slow.

## Known limits

- **Whether the checkbox text renders bold is unconfirmed.** Stripe's docs promise Markdown bold
  for `custom_text.submit` and `after_submit`, and for `terms_of_service_acceptance` say only "To
  use your own terms, insert a Markdown link" (read 2026-12-30). The ticket's own reading of the
  API reference says bold and links both work. If NEU-3418's box finds the sentence not bold,
  the fix is a ticket of its own: the bold sentence moves to `custom_text.submit`, above the
  button, and the checkbox keeps the agreement to the terms.
- **An unset terms URL in Stripe stops all selling.** The API reference says "There must be a
  valid terms of service URL set in your Dashboard settings" and does not say what a session
  without one answers. Nothing at boot can see it. A buyer would get `/subscribe`'s "We couldn't
  open checkout". NEU-3418's first test checkout, and Tom's live purchase before the launch
  notice, are what catch it. The docs do not say whether a sandbox, test mode and live mode
  share the setting, so it is set and checked in each.
- **Stripe names no time for the consent** on the session object. The session's own creation
  and completion times stand for it.
- **The confirmation is as right as the mirror at that moment.** A plan switched in the portal
  later is not re-confirmed by us; Stripe mails its own receipt.
- **The mail is sent once and not retried** (NEU-3414). A buyer whose mail was lost has no
  confirmation of ours. Stripe's receipt and trial reminder still reach them.
- The first-charge time is Eastern for every buyer, as in the renewal notice.

References: Linear NEU-3440, NEU-3400, NEU-3405, NEU-3418, NEU-3442; ADR-0038; Stripe docs read
2026-12-30 (Checkout Sessions API `consent_collection` and `custom_text`; *Customize text and
policies*; *Manage trial compliance*).
