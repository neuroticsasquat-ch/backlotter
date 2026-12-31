# Billing — runbook

How Stripe is set up for backlotter, how the subscription lifecycle is proven on a test clock, how
billing goes on sale, and how it comes off.

- **Why and what:** [ADR-0038](../adr/0038-we-sell-the-subscription-ourselves-through-stripe-in-the-us-only.md),
  [project spec](../specs/bl-subscription-and-billing-project-spec.md) (§2 for the SB numbers).
  How the code behaves, and what each log line means: `AGENTS.md` → *Billing*.
- **The order:** §1 in a sandbox → §2 with the sandbox's keys → §3 → §4 → §5 → §1 again in live
  mode → §6. Nothing is sold before §6.
- **Dashboard names** are from Stripe's docs and the setup of 2026-12-31. If a label has moved, follow
  the link.
- **Every command** runs from a machine that has `ssh vm-01`, and only reads, except the two that
  call `scripts/rehearse_billing.py`.

## 1. Set up the Stripe account

Do all of this **twice: in a sandbox first, then in live mode**. A sandbox's settings are its own,
so nothing set in it carries over. Use a sandbox and not the older *test mode*, which shares some
settings with live mode.

**The account.** Each app has a Stripe account of its own, all under one login,
`vendors@neuroticsasquat.ch`. To add one: the menu at the top left → **New account**.

**The sandbox.** Stripe makes one with the account, so there is none to create. Check the banner says
you are in it before each page below.

**Live mode.** Activate the account first: it asks for the business details, an identity and a bank
account.

### 1.1 Public details

<https://dashboard.stripe.com/settings/public>

1. Business name: `Backlotter`.
2. Statement descriptor: `BACKLOTTER`. No longer: Stripe writes `* TRIAL OVER` from the 11th
   character on the first charge after a trial.
3. Support email: `support@backlotter.com`. Support site: `https://backlotter.com/support`.
4. Terms of service: `https://backlotter.com/terms`.
5. Privacy policy: `https://backlotter.com/privacy`.

**Until the account is activated this page is locked**, in the sandbox too ("You haven't added business
information yet"). Do the test run without it: on 2026-12-31 the sandbox opened Checkout with no terms
URL set, and the links in the checkbox are our own.

**In live mode, set the terms URL before selling.** Stripe's API reference says a session that
requires the terms checkbox needs one. If it refuses, `/subscribe` says "We couldn't open checkout".
The API does not show either URL, so check them on the page.

### 1.2 Tax

<https://dashboard.stripe.com/settings/tax>

1. **Get started**, and enter the head office address. A sandbox does not copy it.
2. Preset product tax code: `txcd_10103000`, *Software as a service (SaaS) - personal use*. It is
   the closest to what we sell; an accountant's answer replaces it.
3. Default tax behavior: **Exclusive**. The terms say the price does not include sales tax.
4. Add no registration. Stripe calculates no tax for a state until one is added. Register in a
   state when Stripe reports its threshold (ADR-0038).

### 1.3 The product and its two prices

<https://dashboard.stripe.com/products>

1. **Create product**, named `Backlotter`, with the tax code from §1.2.
2. Add a price: recurring, `4.00` USD, every **month**, **Include tax in price: No**.
3. Add a second price to the same product: recurring, `40.00` USD, every **year**, **Include tax in
   price: No**. Check it on both: a price left without the setting saves anyway, and once set it
   cannot be changed.
4. Copy both price IDs (`price_…`). They go in Coolify (§2).

The site repeats both figures in `frontend/src/lib/subscription.ts`.

### 1.4 Payment methods

<https://dashboard.stripe.com/settings/payment_methods>

1. Leave **Cards** on, with Apple Pay and Google Pay.
2. Turn everything else off, Link and bank debit (ACH) included.

A purchase we cancel is refunded only if its payment has settled, and Stripe does not retry most
other methods. A sandbox turns some on by itself, so check it there too. Go by this page: the API also
lists methods the page does not show, such as Affirm and PromptPay.

### 1.5 Failed payments

<https://dashboard.stripe.com/revenue_recovery/retries>

1. Card payments → **Manage**: Smart Retries, **8 times within 1 week**.
2. When the first payment attempt for a renewal fails: leave the subscription **past due**.
3. If all retries fail: **Cancel the subscription**, and leave the invoice past due.
4. A subscription is active when its **most recent invoice** is settled.
5. Leave **Automations** (<https://dashboard.stripe.com/billing/automations>) empty: one can
   override this policy, and a test clock cannot be put on a customer while any exists.

`BILLING_GRACE_DAYS` (7) is the same week. Change the two together.

### 1.6 Emails to customers

<https://dashboard.stripe.com/settings/billing/automatic>

1. **Send a reminder email 7 days before a free trial ends: on**, linking to a Stripe-hosted page
   (SB-24). The terms promise this mail.
2. **Send emails about upcoming renewals: off.** We send that notice ourselves (SB-20), and
   leaving this on sends two.
3. Emails about expiring cards: **on**. About failed bank debits: **off**, since we take none.
4. The one-time "trial over" message in the statement descriptor: **on**.
5. Payments that need confirmation: 3D Secure Radar rules **off**, a Stripe-hosted confirmation link
   **on**, and a subscription incomplete for 7 days is **cancelled**.
6. Disputed payments: leave the subscription past due.

<https://dashboard.stripe.com/revenue_recovery/emails>

7. **Send emails when card payments fail: on.** We send no such mail.

<https://dashboard.stripe.com/settings/emails>

8. **Successful payments** and **Refunds: on.** These are the receipts, which we do not send either.

In a sandbox, check these as settings and expect no mail: Stripe sends no receipt from one, and its
docs disagree about the trial reminder.

### 1.7 The Customer Portal

<https://dashboard.stripe.com/settings/billing/portal>

1. **Cancel subscription: on**, at the **end of the billing period**.
2. **Switch plan: on**, with both prices from §1.3. Prorate, invoice at once, and apply a downgrade
   immediately.
3. Under **Upgrades and downgrades**, **End trials on subscription updates: off**, so that switching
   plans in the trial does not charge the card.
4. **Payment methods** and **Invoice history: on**.
5. **Update quantities**, **Promotion codes**, **Pause subscriptions** and every retention offer:
   **off**. A paused subscription gives no access.
6. **Save**. A portal that was never saved does not open.

### 1.8 The webhook

<https://dashboard.stripe.com/webhooks>

1. **Create an event destination**, for events from **your account**.
2. Payload format: **Snapshot**. API version: the one this prints (`2026-12-16.endive` with
   `stripe` 17.2.0):

   ```bash
   ssh vm-01 'docker exec $(docker ps -qf name=upmovies-backend-m23utbof9z9l4jrm74k400io) python -c "import stripe; print(stripe.api_version)"'
   ```

   If it is not offered, take the nearest one. Never one older than `2025-03-31.basil`, on which
   every invoice event fails.
3. Select these eight events and no others:

   ```
   checkout.session.completed
   customer.subscription.created
   customer.subscription.updated
   customer.subscription.deleted
   invoice.paid
   invoice.payment_failed
   charge.refunded
   charge.dispute.created
   ```

4. Destination type: **Webhook endpoint**. URL: `https://api.backlotter.com/billing/webhook`.
5. Create it, then **Reveal secret** and copy it (`whsec_…`). It goes in Coolify (§2).

## 2. Set the Coolify variables

On **both** resources, `backlotter-backend` (the API) and `backlotter-worker`, with the same values.
The worker runs the reconcile, the renewal notices and the purge, which deletes Stripe customers.

| Variable | Test run | Live |
|---|---|---|
| `STRIPE_SECRET_KEY` | the sandbox's secret key (`sk_test_…`) | the live one (`rk_live_…` or `sk_live_…`) |
| `STRIPE_WEBHOOK_SECRET` | the sandbox endpoint's | the live endpoint's |
| `STRIPE_PRICE_MONTHLY`, `STRIPE_PRICE_ANNUAL` | the sandbox's price IDs | the live ones |
| `BILLING_ENABLED` | **`false`** | `false`, then `true` (§6 step 3) |
| `SUPPORT_EMAIL` | set by NEU-3406: confirm it only | the same |
| `BILLING_GRACE_DAYS`, `RENEWAL_NOTICE_DAYS_ANNUAL`, `RENEWAL_NOTICE_DAYS_MONTHLY` | leave at 7, 30 and 7 | the same |

The secret keys are at <https://dashboard.stripe.com/apikeys>. A new live account has none:
**Create secret key**, with **Full access—except sensitive operations**. What that leaves out (payouts,
issuing cards, fund transfers, Connect accounts) we never call. The key starts with `rk_live_`. Copy it
to the password manager at once.

1. Set the variables on `backlotter-backend`, then **Redeploy**.
2. Set them on `backlotter-worker`, then **Redeploy**. The deploy gate refuses while a job runs:
   redeploy again once it ends (`AGENTS.md` → *The deploy gate*).
3. Check both with the command below. It prints no secret.

```bash
ssh vm-01 'for n in upmovies-backend-m23utbof9z9l4jrm74k400io backlotter-worker-frohfcyncbl7f2frdvzw3jwb; do docker exec $(docker ps -qf name=$n) python -c "
from upmovies.config import get_settings, secret_value
s = get_settings()
key = secret_value(s.stripe_secret_key) or str()
print(dict(billing=s.billing_enabled, key=[m for m in (\"test\", \"live\") if f\"_{m}_\" in key] or \"unset\", webhook_secret=bool(secret_value(s.stripe_webhook_secret)), monthly=s.stripe_price_monthly, annual=s.stripe_price_annual, support=s.support_email, grace_days=s.billing_grace_days, waitlist=s.waitlist_open))
"; done'
```

Expected: two identical lines, with `key` `['test']` for the test run, `support`
`Backlotter <support@backlotter.com>`, and no empty value.

**`SUPPORT_EMAIL` must match the frontend's constant** (`frontend/src/lib/support.ts`). Boot checks
it only when `BILLING_ENABLED=true`, so for the test run this line is the check: with it empty on the
worker, every renewal notice fails.

## 3. Before the test run

**The test run is done in production, in the sandbox, with `BILLING_ENABLED=false`**, so no visitor
is offered a test subscription. What follows from that:

- `/subscribe` is a 404 and `/billing/checkout` refuses. A Checkout is opened with
  `scripts/rehearse_billing.py checkout`, which calls what the route calls.
- After paying, Stripe returns the buyer to `/subscribe/done`, **which is a 404 too. That is
  expected.** The purchase is complete.
- *Manage subscription* in settings fails. Open the portal from Stripe instead: the customer's page →
  **⋯** → **Open customer portal**.
- The buyers become real accounts in the production database. §5 removes them.

**The buyers** are `support+clock-a@backlotter.com` to `support+clock-d@backlotter.com`. Google
delivers them all to the support inbox. Send a mail to `support+clock-a@backlotter.com` first and
see it arrive.

**The cards**, with any future expiry, any CVC and a US address:

| Card | Behaves as |
|---|---|
| `4242 4242 4242 4242` | always pays |
| `4000 0000 0000 0341` | can be saved, and every charge fails |

**The clock.** To advance it:

1. Open the subscription's page in Stripe.
2. **Run simulation**.
3. Set the date and time.
4. **Advance time**, and wait for the banner to show the new time.

The first time puts a test clock on that customer for good. It starts at the real time and only goes
forward, by at most two billing intervals at once. The steps below add 2 hours to each date because
Stripe holds a renewal's invoice as a draft for an hour before charging it.

**The query.** Run it after every step, a few seconds after Stripe says the clock is ready. Times
are New York's.

```bash
ssh vm-01 'docker exec -e PGTZ=America/New_York mqxxit45ifsivt17b5rl5d2s psql -U postgres -d postgres -x -c "SELECT u.email, s.status, s.plan, s.trial_end, s.current_period_end, s.cancel_at_period_end, s.past_due_since, s.paid_until, u.entitled_until, s.renewal_notice_for, u.purge_after, s.stripe_subscription_id FROM app.user u LEFT JOIN app.subscription s ON s.user_id = u.id WHERE u.email LIKE \$\$support+clock-%\$\$ ORDER BY u.email"'
```

`entitled_until` must equal `paid_until` on every row, since no test buyer has a comp.

**Simulated and real time differ in one place.** While a subscription runs, every date is Stripe's,
so it is the simulated one. When it **ends**, `paid_until` becomes the *real* time we heard of it,
because our own clock did not move. In the steps below, "now" means that.

**If a row does not change,** open the endpoint's **Event deliveries** in Stripe. A failed delivery
shows our answer, and the API's log has the reason. The events handled so far:

```bash
ssh vm-01 'docker exec mqxxit45ifsivt17b5rl5d2s psql -U postgres -d postgres -c "SELECT id, type, received_at FROM app.stripe_event ORDER BY received_at DESC LIMIT 10"'
```

## 4. The test run

### 4.1 Buyer A: the whole lifecycle, monthly

**First checkout**

1. Open a Checkout, and open the URL it prints in a private window:

   ```bash
   ssh vm-01 'docker exec $(docker ps -qf name=backlotter-worker-frohfcyncbl7f2frdvzw3jwb) python scripts/rehearse_billing.py checkout monthly'
   ```

2. Check the page before paying: a terms checkbox, with the renewal sentence **in bold**, and links
   that open `/terms` and `/privacy`. If the sentence is not bold, open a fix ticket: it moves to
   `custom_text.submit` (NEU-3440).
3. Fill it in with `support+clock-a@backlotter.com` and the card that pays. Leave the box unticked and
   try to subscribe. Expected: it refuses.
4. Tick the box and subscribe.
5. Run the query. Expected: `status` `trialing`, `trial_end` 14 days from now, and
   `current_period_end`, `paid_until` and `entitled_until` all equal to it.
6. Read the mail "Set a password for your Backlotter account". Expected: the Monthly plan at $4.00,
   and a first-charge date that is the trial end Stripe shows, on New York's calendar.
7. Follow its link and set a password.

**Trial end and first charge**

8. Advance the clock to 2 hours after `trial_end`.
9. Run the query. Expected: `active`, and `current_period_end`, `paid_until` and `entitled_until` one
   month after `trial_end`. Stripe shows a paid invoice for $4.00.

**Renewal notice**

10. Send it:

    ```bash
    ssh vm-01 'docker exec $(docker ps -qf name=backlotter-worker-frohfcyncbl7f2frdvzw3jwb) python scripts/rehearse_billing.py renewal-notice --email support+clock-a@backlotter.com'
    ```

    Expected: `renewal notices: 1 sent, 0 late, 0 failed` (more, if another monthly buyer is `active`
    by now: the pass covers every subscription), one mail "Your Backlotter subscription
    renews on …" with the date of `current_period_end`, and `renewal_notice_for` equal to it. Run it
    again: `0 sent`.

    **Running the `purge` job does not send it.** The job goes by the real date, on which this
    renewal is weeks away. The command runs the job's own pass with the date moved to 7 days before
    the renewal (30 for an annual plan).

**The reconcile**

11. In the Prefect UI, **Run** `backlotter-purge/scheduled`. Then:

    ```bash
    ssh vm-01 'docker exec mqxxit45ifsivt17b5rl5d2s psql -U postgres -d postgres -x -c "SELECT started_at, status, detail, error FROM ingest.ingest_run WHERE kind = \$\$purge\$\$ ORDER BY started_at DESC LIMIT 1"'
    ```

    Expected: `succeeded`, with `reconcile: 1 checked, 0 repaired, 0 failed` and
    `renewal notices: 0 sent, 0 late, 0 failed`. More are checked if other buyers have started.

**Renewal**

12. Advance to 2 hours after `current_period_end`.
13. Run the query. Expected: `active`, with the three dates one month later. Stripe shows a second paid
    invoice.

**Failed renewal**

14. In Stripe, change the card **on the subscription**. The customer's default is not enough: a
    subscription bought in Checkout keeps its own card.
    1. On the customer's page, **Payment methods** → **Add card**: `4000 0000 0000 0341`.
    2. On the subscription's page, **Actions** → **Update subscription**.
    3. Choose the new card as the payment method.
    4. Save.
15. Advance to 2 hours after `current_period_end`.
16. Run the query. Expected: `past_due`, `past_due_since` the time of the failed charge, and
    `paid_until` and `entitled_until` exactly 7 days after `past_due_since`.

    `past_due_since` is today's real date, not the simulated one: an event sent by a test clock
    carries real time (seen on 2026-12-31). Check only the 7 days. In live mode the two are the same.

**The week of retries, then cancellation**

17. Advance to 8 days after the failed charge.
18. Run the query. Expected: `canceled`, and `paid_until` and `entitled_until` now, or unchanged if
    they were already past. Stripe shows the retries on the unpaid invoice.

### 4.2 Buyer B: cancels in the portal, comes back, deletes a paid account

1. Open a Checkout (§4.1 step 1). Buy as `support+clock-b@backlotter.com` with the card that pays, and
   set the password from the mail.
2. Advance to 2 hours after `trial_end`. Expected: `active`.
3. Open the customer portal from the customer's page in Stripe, and cancel the subscription.
4. Run the query. Expected: still `active`, `cancel_at_period_end` `t`, and `entitled_until` still
   `current_period_end`. **Access is kept to the period's end.**
5. Advance to 2 hours after `current_period_end`. Expected: `canceled`, and `entitled_until` now.
   Stripe shows no new charge.

**Buying again, signed out** (NEU-3442)

6. Note the row's `stripe_subscription_id`. Open a Checkout (§4.1 step 1) and buy again with the
   same address, `support+clock-b@backlotter.com`.
7. Expected, in Stripe: the new subscription is `canceled`, nothing was charged, and its cancellation
   comment is "The account has already had its free trial." **Do not edit that comment:** a retried
   event reads it.
8. Run the query. Expected: the row is as it was, with the same `stripe_subscription_id`. (The new
   Stripe customer is kept in `other_stripe_customer_ids`, for the purge to delete.) One mail arrives: "Your Backlotter account has had its free trial".

**Buying again, signed in**

9. Open a Checkout as that account:

   ```bash
   ssh vm-01 'docker exec $(docker ps -qf name=backlotter-worker-frohfcyncbl7f2frdvzw3jwb) python scripts/rehearse_billing.py checkout monthly --email support+clock-b@backlotter.com'
   ```

    This is what the site's own route does for a signed-in account. The route and the page are off
    with billing, so §6 step 5 looks at the page.
10. Expected on the page: no trial, and $4.00 due today. Pay. Then the query shows `active`, a new
    `stripe_subscription_id`, and `entitled_until` a month from now.

**Deleting the account in a paid period** (NEU-3412)

11. Advance the **new** subscription's clock by 10 days.
12. Sign in at <https://backlotter.com/login> as `support+clock-b@backlotter.com`, and delete the
    account at <https://backlotter.com/me/settings>.
13. Run the query. Expected: `canceled`, `entitled_until` now, and `purge_after` 14 days from today.
14. Expected in Stripe: a partial refund on the $4.00 payment, about two thirds of it. The deletion mail
    names the same amount.
15. Check the log:

    ```bash
    ssh vm-01 'docker logs --since 1h $(docker ps -qf name=upmovies-backend-m23utbof9z9l4jrm74k400io) 2>&1 | grep -cE "has no unused time to refund|could be refunded"'
    ```

    Expected: `0`. Anything else means Stripe's final invoice did not hold the credit where the code
    reads it (`billing_service._refund_unused`): stop, and open a fix ticket before going live.

### 4.3 Buyer C: annual, then refunded

1. Open a Checkout for the annual plan:

   ```bash
   ssh vm-01 'docker exec $(docker ps -qf name=backlotter-worker-frohfcyncbl7f2frdvzw3jwb) python scripts/rehearse_billing.py checkout annual'
   ```

2. Buy as `support+clock-c@backlotter.com` with the card that pays, and set the password from the mail.
   Expected in the mail: the Annual plan at $40.00.
3. Advance to 2 hours after `trial_end`. Expected: `active`, and `entitled_until` a year after
   `trial_end`.
4. Send the renewal notice:

   ```bash
   ssh vm-01 'docker exec $(docker ps -qf name=backlotter-worker-frohfcyncbl7f2frdvzw3jwb) python scripts/rehearse_billing.py renewal-notice --email support+clock-c@backlotter.com'
   ```

   Expected: `1 sent, 0 late, 0 failed`. An annual notice on any later day than the 30th would count
   as late.
5. In Stripe, open the $40.00 payment and refund it in full.
6. Run the query. Expected: `canceled`, and `entitled_until` now. **Access ends at once**, and Stripe
   shows the subscription cancelled.

### 4.4 Buyer D: deletes the account in the trial

1. Open a Checkout (§4.1 step 1). Buy as `support+clock-d@backlotter.com` with the card that pays, and
   set the password from the mail. No clock is needed.
2. Sign in and delete the account at <https://backlotter.com/me/settings>.
3. Run the query. Expected: `canceled`, `entitled_until` now, `purge_after` set. Stripe shows no charge
   and no refund, and the deletion mail names no refund.

## 5. After the test run

**Do this before the keys change.** A subscription left running in the sandbox cannot be read with a
live key, so the reconcile would fail every day until its row is gone.

1. In the sandbox, cancel every subscription not already cancelled, **immediately**.
2. Run the query (§3). Expected: every row is `canceled`.
3. Sign in as `support+clock-a@backlotter.com` and delete the account. B and D are deleted already. Keep
   C for §6.
4. In the sandbox, delete the webhook endpoint. It would go on calling production, with a signature the
   live secret refuses.

The purge removes the deleted accounts 14 days later. It asks Stripe to delete their customers with
the live key, which does not know them, and takes that for already gone. The simulations delete
themselves after 30 days.

## 6. Go live

1. Do all of §1 in **live mode**. Read §1.1 twice: a missing terms URL can stop every sale. Check
   that the trial reminder (§1.6) is shown as on.
2. Do §2 with the live values, **`BILLING_ENABLED` still `false`**. Expected from its check: `billing`
   `False` and `key` `['live']`, twice, with nothing empty. Nothing is on sale yet, so a wrong value can
   be put right here.
3. Set `BILLING_ENABLED=true` on both resources, and **Redeploy** both. Expected from §2's check:
   `billing` `True`, twice. The API refuses to boot with a value missing, and its log names it.
   **The worker boots anyway**, and its next `purge` fails: so read the worker's line too.
   **Subscribing is open to everyone from here.**
4. Check the site:

   ```bash
   curl -s https://api.backlotter.com/auth/signup-policy
   curl -s -o /dev/null -w '%{http_code}\n' https://backlotter.com/subscribe
   ```

   Expected: `"billing_enabled":true`, then `200`.
5. Sign in as `support+clock-c@backlotter.com` and open <https://backlotter.com/subscribe>. Expected:
   each plan says "charged today" and no trial is offered. Buy nothing. Then delete that account.
6. Buy the **monthly** plan at <https://backlotter.com/subscribe> with a real card, on an address with
   no comp. NEU-3419 checks this subscription's first charge and first renewal, so leave it running.
7. Check it, on the row with the address you bought with. Expected: `trialing`, and `entitled_until` equal to `trial_end`, 14 days from now. Stripe,
   in live mode, shows the same.

   ```bash
   ssh vm-01 'docker exec -e PGTZ=America/New_York mqxxit45ifsivt17b5rl5d2s psql -U postgres -d postgres -x -c "SELECT u.email, s.status, s.plan, s.trial_end, s.paid_until, u.comp_until, u.entitled_until FROM app.subscription s JOIN app.user u ON u.id = s.user_id ORDER BY s.created_at DESC LIMIT 5"'
   ```

8. If the address was new, set a password from the mail's link. Signed in as that account, open <https://backlotter.com/me/settings> → **Manage subscription**.
   Expected: Stripe's portal opens and shows the plan.
9. Open <https://backlotter.com/admin/waitlist> → **Send launch notice**, and confirm. **It cannot be
   recalled.** Expected: a `sent` count. If any failed, press it again the same day. An
   address Resend refuses fails on every press: delete its entry.
10. Set `WAITLIST_OPEN=false` on both Coolify resources and **Redeploy** both. The first notice sent
    starts the 30 days after which the whole list is deleted, late joiners included.
11. Check it:

    ```bash
    curl -s https://api.backlotter.com/auth/signup-policy
    ```

    Expected: `{"invite_required":true,"waitlist_open":false,"billing_enabled":true}`.

## 7. Roll back

**To stop selling:** set `BILLING_ENABLED=false` on both resources and **Redeploy** both. Leave the four
Stripe settings as they are.

- `/subscribe` and every link to it go, and no Checkout can be opened.
- **Existing subscribers keep everything**: Stripe goes on charging them, and the webhook, the
  reconcile and the renewal notices go on working.
- **They cannot open the portal from settings.** The terms say they can cancel there, so while billing
  is off cancel for anyone who writes to `support@backlotter.com`: in Stripe, **Cancel subscription**, at
  the end of the period.
- A Checkout already open can still be paid. The webhook handles it.

**To end the service:** as above, then in Stripe cancel each subscription immediately and refund the
unused part of its period by hand. The terms promise that (§4, *Refunds*).

The launch notice has no rollback.

## 8. Changing things later

- **A price:** Stripe prices cannot be edited. Add a new price to the product, put its ID in Coolify on
  both resources and in the portal's plan list (§1.7), and change `frontend/src/lib/subscription.ts` and
  the terms. Existing subscribers stay on the old price. Moving them needs 30 days' notice by mail
  (terms §4).
- **The checkbox text in Checkout** is ours, from `billing_service._terms_acceptance`. It names no
  price, so a price change does not touch it.
- **The `stripe` package past a major version** changes the API version. Set the endpoint's to match
  (§1.8).
- **The support address** is in four places: `AGENTS.md` → *Billing*.
