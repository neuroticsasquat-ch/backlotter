# NEU-3405 — Terms and privacy revised for subscriptions

**Ticket:** NEU-3405 · **Story:** NEU-3400 · **Project spec:**
`bl-subscription-and-billing-project-spec.md` (SB-4, SB-5, SB-11 to SB-13, SB-19 to SB-25; M4) ·
**Blocks:** NEU-3418 · **Blocked by:** nothing · **ADR:** 0038 (stands; no ADR is added)

Written by `/personal:planit NEU-3405` on 2026-12-30, from an interview with Tom. Every sentence
in *The wording* below was approved in that interview and goes into the pages verbatim. Where
this file and the ticket differ, this file governs. They differ on refunds (D-3): the ticket says
"no refunds except the unused part on account deletion", and Tom added two more exceptions.

None of this is legal advice. The legal reading behind it is Tom's comment of 2026-12-28 on the
ticket and SB-20 to SB-25.

## Problem

`/terms` and `/privacy` describe a free site. A buyer agrees to them when paying, and they say
nothing of the price, the trial, renewal, cancellation, refunds, Stripe or the US-only sale.

**Evidence.** `frontend/src/content/legal/terms.md` (dated 2026-10-11) has no section on payment.
`frontend/src/content/legal/privacy.md` (dated 2026-12-02) does not contain the word "Stripe".

## Decisions

**D-1. One new terms section, `4. Subscriptions and Billing`,** after `3. Your Account`. The
sections after it renumber (old 4 to 12 become 5 to 13).

**D-2. A price change is announced by email exactly 30 days before the first renewal charged at
the new price,** for both plans. Any other material change to section 4 gets the same 30 days.
California allows 7 to 30 days and New York 5 business days to 30, so "at least 30 days" could
overshoot and a fixed figure cannot.

**D-3. Three refund exceptions, not one.** No refunds, except: on account deletion (SB-13); when
we end a subscription for any reason but the subscriber's breach of the terms, or stop offering
the service; and where the law requires one. The second closes a gap: the termination section
lets us end access "with or without cause", which read with "no refunds" let us keep a year's
payment. Such a refund is made by hand in the Stripe dashboard. SB-5 in the project spec is
amended to match.

**D-4. A buyer must be 18.** Reading the site and holding an account stay at 13. Nothing enforces
it: it is the buyer's statement, like the billing country.

**D-5. Cancelling is the settings page, with email as the fallback** for someone who cannot sign
in (a mistyped Checkout address, project spec §7). Tom acts on such a mail in the Stripe
dashboard.

**D-6. The terms state the notices we send and their days** (SB-20 to SB-24), as Tom's comment
asked.

**D-7. The renewal paragraph is bold.** Vermont wants the renewal clause in bold for a term of a
year or more.

**D-8. Section 4 survives termination,** so a refund owed to a closed account is still owed.

**D-9. No notice of this revision goes to existing accounts.** Section 4 binds only someone who
buys, and nothing changes for an account without a subscription, so nothing material changes for
the accounts that exist today (invited and comped).

**D-10. The terms name `support@backlotter.com` and do not link `/support`,** which does not
exist until NEU-3406. That ticket picks the mailbox; if it picks another address it changes this
one.

**D-11. The privacy policy lists every column of `app.subscription`** in words, says what Stripe
receives from the buyer and from us, and says what deletion removes. §10 is not changed: the
export's missing subscription is NEU-3441.

## Rejected

- **Subscription terms on a page of their own** (`/terms/billing`). A buyer agrees to one
  document, and the renewal notice links one URL.
- **Appending the new section as 13** to avoid renumbering. Billing would sit after Contact.
  Nothing links a terms section by number from outside the file.
- **"At least 30 days" for a price change.** See D-2.
- **No refund when we end a subscription.** See D-3.
- **A retention figure for payment records** ("seven years"). It would be Stripe's promise to
  keep, not ours.
- **Doing the consent work here** (a terms link on `/subscribe`, a terms checkbox in Checkout,
  the confirmation in the welcome mails). It touches `/subscribe`, the gateway and two mail
  templates, and is NEU-3440.

## The wording

Typography: straight quotes and plain hyphens are as written here. The bold lead-ins are part of
the text.

### `frontend/src/content/legal/terms.md`

1. `**Last updated: <date>**`: the date of the commit, `YYYY-MM-DD`.

2. §2 *Eligibility* gains a last sentence:

   > You must be at least 18 to buy a subscription.

3. §3 *Your Account*: the last paragraph gains, after "You may delete your account at any time.":

   > Deleting your account cancels your subscription (see Section 4).

4. A new section after §3:

   ```markdown
   ## 4. Subscriptions and Billing

   Some features of the Service need a paid subscription.

   **Plans and price.** A subscription is on one of two plans: $4 a month or $40 a year. Prices are in US dollars and do not include sales tax, which is added at checkout where it applies.

   **United States only.** Subscriptions are sold only to buyers with a billing address in the United States. If you give a billing address elsewhere, we cancel the subscription and refund anything it charged.

   **Free trial.** Your first subscription starts with a 14-day free trial. We take your card details when you subscribe and charge the plan's price when the trial ends, unless you cancel before then. The date of that first charge is shown before you pay. Each account gets one trial: if you have subscribed before, you are charged when you subscribe.

   **Automatic renewal. Your subscription renews automatically. At the end of each paid period, a month or a year, we charge your card the plan's price for the next one, until you cancel.**

   **Notices.** We email you before each renewal: 30 days before an annual renewal and 7 days before a monthly one. On the monthly plan, once a year that email comes 30 days before the renewal instead of 7. Stripe, our payment processor, emails you a reminder 7 days before your trial ends.

   **Cancelling.** You can cancel at any time. To cancel, open Settings and choose Manage subscription. If you cannot sign in, write to support@backlotter.com and we will cancel it for you. After you cancel you are not charged again, and you keep access until the end of the period you have paid for, or the end of your trial.

   **Refunds.** We do not refund a payment once it is made, with three exceptions. If you delete your account, we cancel your subscription at once and refund the unused part of the period you paid for. If we end your subscription for any reason other than your breach of these Terms, or stop offering the Service, we refund the unused part of the period you paid for. And we refund where the law requires it.

   **Failed payments.** If a renewal charge fails, it is retried for 7 days, and you keep access during that time. If no retry succeeds, your subscription ends.

   **Changes to the price or to this section.** If we change the price of your plan, we will email you 30 days before the first renewal charged at the new price. The new price never applies to a period you have already paid for, and if you cancel before that renewal you are not charged it. If we make any other material change to this section, we will email you 30 days before it takes effect.

   **When a subscription ends.** The features that need a subscription are hidden. Nothing you saved is deleted, and it is there again if you subscribe later.

   **Payment processing.** Payments are handled by Stripe. We do not receive or store your card number. Our [Privacy Policy](/privacy) describes what we share with Stripe.
   ```

5. Old §4 to §12 become §5 to §13, headings only; their text is unchanged except in the
   termination section (now §11):

   - after "with or without cause or notice." add:

     > If you have a subscription, Section 4 says what we refund.

   - "(including Sections 5, 6, 8, 9, and 11)" becomes "(including Sections 4, 6, 7, 9, 10,
     and 12)".

The seven points of the ticket, and where each lands: two plans (*Plans and price*); the trial
with the card first (*Free trial*); automatic renewal (*Automatic renewal*); cancel any time with
access to the end (*Cancelling*); refunds (*Refunds*, with D-3); US billing addresses only
(*United States only*); how a price change is announced (*Changes to the price or to this
section*).

### `frontend/src/content/legal/privacy.md`

1. `**Last updated: <date>**`: the same date.

2. §1, under **Information you provide**, a new bullet after *Waitlist*:

   > **Subscription and payment** — if you subscribe, you give your name, billing address and card details to Stripe, our payment processor, on Stripe's own pages. We do not receive or store your card number.

3. §1, under **Information from third parties**, a new bullet after the TMDB one:

   > From Stripe, if you subscribe: your email address, the name you gave at checkout, the country of your billing address, and the state of your subscription. We keep your Stripe customer and subscription identifiers, your plan and its price, the subscription's status, the dates of your trial, paid period and renewal, whether it is set to end, when a payment failed, and which renewal we last sent you a notice about. We read the billing country to confirm the sale is in the United States and do not keep it or the rest of your billing address.

4. §2, two new bullets after "Tell you when subscriptions open, if you joined the waitlist;":

   > Take payment for a subscription and give your account the access it pays for;
   >
   > Tell you before a subscription renews or its price changes;

5. §3, a new last paragraph:

   > If you subscribe, we email you about the subscription: a link to set your password, a notice before each renewal, and notice of a price change. Stripe sends receipts and a reminder before a trial ends on our behalf. These are not marketing, and you receive them for as long as you have a subscription.

6. §6: the *Service providers* examples become "(e.g., hosting, email delivery, payment
   processing, error monitoring)", and a new paragraph goes between the bullet list and "We do
   **not** share…":

   > Stripe processes subscription payments. It receives what you enter at checkout and, from us, the plan you chose and, if you are signed in, your email address and an identifier for your account. Stripe uses this to take payment, calculate sales tax, prevent fraud and meet its own legal obligations, under [its privacy policy](https://stripe.com/privacy).

7. §7, a new last paragraph:

   > When your account is deleted, we delete our record of your subscription and your customer record at Stripe. Stripe keeps records of the payments themselves for as long as tax and financial law requires.

8. §8, a new last sentence in its one paragraph:

   > Stripe's checkout and billing pages are on Stripe's own site and set their own cookies.

9. §10 and every other section are unchanged. The policy still must not contain
   `support@backlotter.com` (the existing NEU-1569 test).

## What the wording rests on

Each claim was checked against the merged code on 2026-12-30. If one of these changes, the page
is wrong.

| Claim | Where it is true |
|---|---|
| $4 a month, $40 a year; 14-day trial; first-charge date shown | `frontend/src/lib/subscription.ts` (`PLANS`, `TRIAL_DAYS`), `routes/subscribe.tsx` |
| Sales tax added at checkout | `gateway.py` `automatic_tax` |
| Non-US address: cancelled, refunded if charged | NEU-3414, `subscription_us_only` mail |
| One trial per account; a returning buyer is charged at once | SB-4; `/subscribe` prints "charged today". **Not for a signed-out buyer:** see Known limits |
| Notices at 30 and 7 days, and the yearly 30-day one on monthly | NEU-3420, SB-20 to SB-22 |
| Stripe's trial reminder 7 days before | SB-24; a dashboard setting on NEU-3418 |
| Cancelling in the portal keeps access to the period's or trial's end | SB-11 (`trialing`, `active`: the period's end, cancelled or not) |
| Deletion cancels at once and refunds the unused part | NEU-3412, SB-13 (a paid, active subscription only; a trial has nothing to refund) |
| 7 days of retries, then the subscription ends | SB-11, `BILLING_GRACE_DAYS`, the retry policy on NEU-3418 |
| Nothing saved is deleted | SB-12 |
| What we keep | every column of `app.subscription` (`billing/models.py`) |
| The billing country is read and not kept | NEU-3414 reads `customer_details.address.country`; no column holds it |
| The name given at checkout | NEU-3414: a new account's `display_name` |
| What we send Stripe | `create_checkout_session`: the price, `customer_email` and `client_reference_id` for a signed-in buyer |
| Deletion removes our record and Stripe's customer | the `user_id` cascade; the purge (SB-13), which deletes the earlier customers too (NEU-3443). One case is left: see Known limits |
| No Stripe cookie on our pages | the frontend loads no Stripe script (project spec §3) |

## What changes

- `frontend/src/content/legal/terms.md`, `privacy.md`: as above.
- `frontend/src/routes/terms.test.tsx`: the date; each paragraph of §4 asserted inside
  `4. Subscriptions and Billing`; the §2, §3 and §11 additions asserted in their sections; the
  renewal paragraph inside a `<strong>`; the headings numbered 1 to 13 with no gap.
- `frontend/src/routes/privacy.test.tsx`: the date; each new sentence asserted in its section,
  as rows in the existing WL-24 `it.each`.
- The loop that collects a section's text is in `privacy.test.tsx` today. Move it to a helper
  both tests use.
- `docs/specs/bl-subscription-and-billing-project-spec.md`: SB-5 amended (done with this spec).

No route, loader, component or backend file changes. No `CONTEXT.md` change: the wording uses
**subscription**, **plan**, **trial** and **paid period** as the glossary defines them, and adds
no term.

## Acceptance criteria

Each is checked in one sitting. Nothing here waits on a schedule.

1. `/terms` has `4. Subscriptions and Billing` with the twelve paragraphs above, verbatim.
   *`task fe:test -- src/routes/terms.test.tsx`: one assertion per paragraph, scoped to the
   section.*
2. The seven points of the ticket are each present, and none contradicts SB-4 or SB-5 as
   amended. *The same test; the mapping is under* The wording.
3. §2, §3 and §11 carry their additions, the survival list reads "Sections 4, 6, 7, 9, 10, and
   12", and the headings run 1 to 13. *The same test.*
4. `/privacy` names Stripe as the payment processor and lists the billing data kept, with each
   new sentence in its section. *`task fe:test -- src/routes/privacy.test.tsx`.*
5. Both pages show the new date, and `/privacy` still has no `support@backlotter.com`. *Both
   tests.*
6. `task fe:lint && task fe:typecheck && task fe:test` pass (the pre-commit hook runs them).
7. After the merge deploys, both pages serve the new text. *From any terminal:*

   ```bash
   curl -s https://backlotter.com/terms | grep -c "Subscriptions and Billing"
   curl -s https://backlotter.com/privacy | grep -c "Stripe processes subscription payments"
   ```

   *Each prints `1` or more.*

## Out of scope

- **Consent at purchase and the confirmation mail:** NEU-3440, which blocks NEU-3418.
- **The subscription in the data export:** NEU-3441. It does not block the launch.
- **`/support` and the mailbox:** NEU-3406.
- **Sending a price-change mail.** No price change is planned and no code sends one. When one
  is, the mail is its own ticket, and D-2 is its deadline.
- **A way for support to cancel or refund from our admin.** D-3 and D-5 are done by hand in the
  Stripe dashboard. A full refund of the latest charge ends access through the webhook; a
  partial one does not, so cancel the subscription there too.
- No validation ticket: no criterion is slow.

## Known limits

- **Two sentences the code does not fully honour,** found by the review of this change. Neither can
  reach a buyer before NEU-3418 turns billing on, so settle each, in code or in wording, before it:
  - *"Each account gets one trial"* (terms §4). `open_checkout` looks for an earlier subscription
    only when the buyer is signed in, so one who subscribed before and buys signed out gets a
    second trial, which completion then gives to the same account.
  - *"once a year that email comes 30 days before the renewal"* (terms §4). A monthly period can
    be 28 days long, and that notice then goes with fewer than 30 left (`renewal_notice.py`).
- *"we delete … your customer record at Stripe"* (privacy §7) needs a person in one case: an
  account that never had a subscription, whose purchase was undone for a billing address outside
  the US. An error in the log names the customer to delete (`AGENTS.md`, the purge).
- The pages ship before `BILLING_ENABLED=true` (launch order, project spec §6), so for a while
  the terms describe a subscription nobody can buy yet.
- The terms promise notices on exact days. A renewal notice sent late (SB-21) is then a broken
  promise as well as a failed run.
- Four state laws in Tom's comment were not confirmed from primary sources (Connecticut,
  Tennessee, New Jersey, Washington). Nothing here was written for them.

References: Linear NEU-3405, NEU-3400, NEU-3440, NEU-3441; ADR-0038; Stripe docs read 2026-12-30
(Checkout `consent_collection`, trial compliance).
