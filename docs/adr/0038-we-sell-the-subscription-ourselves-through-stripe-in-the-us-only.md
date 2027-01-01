# ADR-0038 — We sell the subscription ourselves, through Stripe, in the US only

**Status:** Accepted 2026-12-28 (bl: Subscription & Billing, NEU-262,
`../specs/bl-subscription-and-billing-project-spec.md`). Settles the decision *bl: Commerce Legal &
Support Surface* required before any billing build.
**Relates to:** ADR-0024 (the product is US-market).

## Context

The subscription is one tier at $4 a month or $40 a year. Someone has to be the seller: the party
that charges the card and owes the tax on the sale.

Selling directly to a buyer in the EU or UK makes us liable for VAT from the first sale, with no
threshold for a seller outside those markets, and for their consumer withdrawal rules. A
merchant of record (Paddle, Lemon Squeezy) takes both on by being the seller, for about 5% plus
50 cents a charge (from memory, not checked), which is over a sixth of a $4 charge. Stripe
charges 2.9% plus 30 cents, 0.7% for Billing and 0.5% for Stripe Tax (stripe.com/pricing, read
2026-12-28): about 46 cents on $4.

The product already describes one market. ADR-0024 made every date, rating and link US-only and
says so on every surface.

## Decision

1. **We are the seller, and Stripe is the processor.** Checkout, the Customer Portal and
   webhooks are Stripe's; there is no merchant of record.
2. **A subscription is sold only to a US billing address.** Checkout requires a billing address.
   Stripe has no setting that limits the billing country, so the webhook that completes a
   purchase reads the country and, for any other, cancels the subscription before its trial has
   charged anything. `/subscribe` says "US only" before the buyer reaches Checkout.
3. **US state sales tax is ours.** Stripe Tax calculates it and watches each state's threshold.
   Registering in a state when its threshold is reached is done by hand.

## Alternatives rejected

- **A merchant of record.** Anyone could buy and no tax would be ours, but the fee is heavy at
  this price, and the product it would let a buyer in Berlin pay for shows them no dates for
  their market.
- **Stripe, worldwide.** The lowest fees and the widest reach, with VAT registration and
  withdrawal handling owed from the first foreign customer.
- **A Radar rule on billing country** instead of the webhook check. It refuses the card before
  the subscription exists, but costs 5 cents a screened transaction and is configuration outside
  the repo that no test covers.

## Consequences

- A reader outside the US can hold a **comp** and cannot hold a **subscription**.
- The country check is on the billing address the buyer types, so it is a statement by the buyer,
  not proof. That is the same standard the tax calculation uses.
- Selling in a second country reopens this ADR and ADR-0024 together.
- The terms, the refund policy and the privacy policy name Stripe and describe a US sale.

## Amendment: the buyer always has an account (2027-01-01, ADR-0039)

Checkout is now started only by a signed-in account with a verified address, so the webhook that
turns a non-US buyer away no longer has to decide whether to make an account: the account exists
and stays a **free account**. A subscription with no trial, which was charged at once, is
refunded as well as cancelled. A reader outside the US can therefore hold a free account or a
**comp**, and still cannot hold a **subscription**.
