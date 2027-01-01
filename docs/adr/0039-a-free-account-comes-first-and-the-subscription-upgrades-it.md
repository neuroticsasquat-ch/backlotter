# ADR-0039 — A free account comes first, and the subscription upgrades it

**Status:** Accepted 2027-01-01 (bl: Free Tier, P-NEU-152,
`../specs/bl-free-tier-project-spec.md`).
**Supersedes in part:** the billing project's SB-3, SB-6, SB-7 and SB-8
(`../specs/bl-subscription-and-billing-project-spec.md`) and the Consumer Pivot's D-37 and D-41
(`../specs/bl-consumer-pivot-project-spec.md`).
**Amends:** ADR-0026 (who writes the timeline hint). **Relates to:** ADR-0019 (a follow is
binary), ADR-0024 and ADR-0038 (US market, US sale).

## Context

Access was all or nothing. An account without a subscription or a comp could follow nothing
(D-37), and the way in was to pay first: a signed-out visitor went straight to Checkout and the
webhook made the account for whatever address they typed (SB-6).

Two things were wrong with that. Nobody could try the product, which is following a film and
hearing about it, and the promotion now planned sends visitors to film pages where the only
offer was a paid one. And a buyer who mistyped their address at Checkout had paid for an account
they could not sign in to, with the receipt sent to the same wrong address. The billing spec
accepted that risk with support as the remedy.

Billing was built and had not been switched on, so no account had been made by a purchase.

## Decision

1. **The account comes first.** Anyone may open a **free account**. Checkout is started only by
   a signed-in account whose address is verified, so a purchase always belongs to an account
   that exists and to an address its holder has proved they read. The webhook never makes an
   account. A completed Checkout it cannot tie to an account is cancelled, refunded if it
   charged, and reported as an error.
2. **A free account follows up to a limit: 5, one number across all four kinds.** It has My
   feed, its own calendar and the weekly digest. Follows beyond the limit, the daily digest,
   imports and the iCal feed need a subscription or a comp. The 14-day trial is unchanged.
3. **Following needs a verified address**, for every account. An unverified account holds
   nothing, so one never verified is purged after 30 days.
4. **Losing access keeps every follow and makes the extra ones dormant.** The latest 5 stay
   live. The reader can make a dormant follow live, and the one live longest goes dormant.
   Regaining access makes them all live at once. This is D-40 carried over: losing access
   suppresses and never destroys.
5. **Which follows are live is worked out on every read and stored nowhere.** Each follow has
   one timestamp, `live_at`, set when it is made and moved to now by *Make live*. An entitled
   account's follows are all live. A free account's are its first 5 by `live_at`, latest
   first. One query builder says so, and every reader that asks what one account's follows
   deliver goes through it: the timeline, the calendar, the decision pass, the digest and its
   slate.

## Alternatives rejected

- **Keep pay-first beside the free account.** One step fewer for a buyer who has decided, but
  the mistyped address stays on that path, and so does the code that works around not knowing
  the account: the trial always carried and cancelled afterwards (NEU-3442), the attach by
  address (SB-8), the set-password mail.
- **A limit per kind.** It guarantees a free reader can try following a person, but it is four
  counts to show and four limits to meet, for a difference in cost that is small at this size.
- **Everything stays live after a lapse, with no new follows until under the limit.** Far less
  to build, and one month's subscription with an import would then buy unlimited follows for
  good.
- **A stored `dormant` flag.** Readers would filter on a plain column, but nothing runs when a
  comp's date passes, so a lapsed account would stay fully live until some sweep found it, and
  every path that changes access (the webhook, the comp routes, the reconcile) would have to
  remember the flags. The derived rule cannot drift and needs no job.
- **A feature flag for the rollout.** Signup is invite-only in production until `SIGNUP_OPEN`
  is set, which is already the switch. A second one would need an off-branch for every rule
  and screen, and would be dead within a week.

## Consequences

- **Entitled** narrows. It no longer means "may follow at all": it means no follow limit, the
  daily digest, imports and the iCal feed. `require_entitled()` leaves the follows, timeline,
  personal calendar and settings routes and stays on imports and the iCal feed. The decision
  pass and the digest stop reading entitlement to decide who is mailed, and read it only for
  the cadence.
- **No account is locked any more.** The frontend's access states are anonymous, hinted,
  unverified, free and ready. *Locked* is what a feature is to a free account.
- **The timeline hint is written for any account with a verified address** (amends ADR-0026),
  because a free account has a timeline too. It still proves nothing.
- **Every per-account read of follows pays for a sort of that account's follows.** The rows are
  found by the primary key's leading column, and the largest account holds 72.
- **The system-wide sets ignore all of this.** The sweep, the credit and company histories and
  the provider poll read every follow, live or dormant, free or entitled, as they already read
  a lapsed account's (D-40): what a dormant follow's entity did must already be recorded when
  the follow is live again. Each free account can add at most 5 entities to that work.
- **A reader outside the US can hold a free account** and can never upgrade it (ADR-0038). The
  signup page says so.
- **Lowering the limit later makes follows dormant on existing free accounts.** Raising it
  costs nothing. That is why it starts at 5.
- Taking the free account away again would lock out every reader who holds one. Treat it as
  permanent.
