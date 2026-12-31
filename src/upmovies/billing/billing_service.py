"""What a Stripe subscription means for an account's access (SB-11), the webhook's events, whose
a completed Checkout is (SB-6, SB-8, SB-9), who may open a Checkout or portal session, and what
deleting an account does to its subscription and its Stripe customers (SB-13).

`apply_subscription` is the one writer of the mirror's status and dates. Everything that hears
from Stripe goes through it with a subscription **just read from Stripe**, never with an event's
payload: Stripe does not deliver events in order, and a payload is as old as its event.

The account's row is locked before that read (`sync_subscription`). Two events for one
subscription can be handled at once, and without the lock the one that read first could write
last, leaving the older state in the mirror."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.errors import AlreadySubscribed, NotFound
from upmovies.app.models import User
from upmovies.app.repos import user_repo
from upmovies.app.services import account_service, entitlement_service, reset_service
from upmovies.billing import billing_mail, stripe_event_repo, subscription_repo
from upmovies.billing.billing_mail import BillingMail
from upmovies.billing.gateway import (
    BillingConfigurationError,
    Event,
    Plan,
    StripeError,
    StripeGateway,
    StripeSubscription,
    expandable_id,
)
from upmovies.billing.models import Subscription
from upmovies.config import Settings
from upmovies.mail import Mailer

logger = logging.getLogger(__name__)

# The plan is read from how often the price recurs and not from its ID: a price change makes a
# new Price object (SB-2), and those who subscribed before it stay on the old one.
_PLAN_BY_INTERVAL = {"month": "monthly", "year": "annual"}

_PAID_STATUSES = frozenset({"trialing", "active"})
_UNPAID_STATUSES = frozenset({"canceled", "unpaid", "incomplete", "incomplete_expired", "paused"})
# Ended for good. Stripe refuses to cancel a subscription in one of these.
_TERMINAL_STATUSES = frozenset({"canceled", "incomplete_expired"})

# SB-4. At 15 days or more, Illinois and Maryland require a notice we do not send (SB-24).
TRIAL_DAYS = 14

# The one country we sell in (SB-9, ADR-0038), as Stripe spells it.
SOLD_IN = "US"

# Left on a subscription cancelled for a deletion that owes a refund, which is how a second request
# knows to finish a refund that failed: nothing was written here, and by then the webhook may have
# marked the mirror ended.
_REFUND_OWED = "Account deletion: the unused part of the paid period is refunded."
# Left on a purchase cancelled because it would start a second trial. The event may fail after the
# cancel, and by its retry the subscription is no longer in trial: this says whose cancel it was.
_TRIAL_USED = "The account has already had its free trial."
# The metadata key, holding the subscription's ID, that marks a refund as a deletion's own.
_DELETION_REFUND = "account_deletion"
# A refund in one of these returned no money.
_VOID_REFUND_STATUSES = frozenset({"failed", "canceled"})

_CHECKOUT_COMPLETED = "checkout.session.completed"
_SUBSCRIPTION_EVENTS = frozenset(
    {
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    }
)
_INVOICE_EVENTS = frozenset({"invoice.paid", "invoice.payment_failed"})
HANDLED_EVENTS = (
    _SUBSCRIPTION_EVENTS
    | _INVOICE_EVENTS
    | {_CHECKOUT_COMPLETED, "charge.refunded", "charge.dispute.created"}
)


async def open_checkout(
    db: AsyncSession, *, stripe: StripeGateway, user: User | None, plan: Plan, settings: Settings
) -> str:
    """Open a Checkout session for `plan` and return its URL. `user` is None for a visitor, whose
    address Stripe collects (SB-6).

    An account that has ever had a subscription gets no second trial (SB-4). `AlreadySubscribed`
    if the one it has has not ended. That includes one Stripe is no longer collecting for, which
    gives no access: a second would leave two to be paid for."""
    subscription = None
    if user is not None:
        subscription = await subscription_repo.get_by_user_id(db, user.id)
        if subscription is not None and subscription.status not in _TERMINAL_STATUSES:
            raise AlreadySubscribed()
    # Nothing was written. This gives the connection back before the wait on Stripe, and a
    # visitor can hold one too: looking up an expired session's cookie took it.
    await db.commit()
    trial = subscription is None
    return await stripe.create_checkout_session(
        plan=plan,
        terms_acceptance=_terms_acceptance(plan, trial=trial, settings=settings),
        success_url=_site_url(settings, "/subscribe/done"),
        cancel_url=_site_url(settings, "/subscribe"),
        client_reference_id=str(user.id) if user is not None else None,
        customer_email=user.email if user is not None else None,
        trial_days=TRIAL_DAYS if trial else None,
    )


def _terms_acceptance(plan: Plan, *, trial: bool, settings: Settings) -> str:
    """What the buyer ticks in Checkout (NEU-3440, whose spec holds the approved wording).

    The renewal clause is in it, and in bold, because the tick is the separate consent to renewal
    that some states ask for. It names no figure: Stripe shows the price beside it."""
    period = billing_mail.PERIOD[plan]
    charged = (
        f"when the {TRIAL_DAYS}-day free trial ends, and then every {period}, my card is charged"
        if trial
        else f"every {period} my card is charged"
    )
    return (
        f"**I agree that my subscription renews automatically: {charged} the price shown here, "
        f"until I cancel.** I agree to the [Terms of Service]({_site_url(settings, '/terms')}) "
        f"and [Privacy Policy]({_site_url(settings, '/privacy')})."
    )


async def open_portal(
    db: AsyncSession, *, stripe: StripeGateway, user: User, settings: Settings
) -> str:
    """Open a Customer Portal session for the account and return its URL. `NotFound` if it has
    never had a subscription: the customer is on that row."""
    subscription = await subscription_repo.get_by_user_id(db, user.id)
    if subscription is None:
        raise NotFound()
    # As in `open_checkout`.
    await db.commit()
    return await stripe.create_portal_session(
        customer_id=subscription.stripe_customer_id,
        return_url=_site_url(settings, "/me/settings"),
    )


def _site_url(settings: Settings, path: str) -> str:
    return f"{settings.public_base_url.rstrip('/')}{path}"


async def handle_event(
    db: AsyncSession, *, stripe: StripeGateway, event: Event, mailer: Mailer, settings: Settings
) -> None:
    """Act on a verified webhook event and commit, once per event ID.

    The ID and the event's effects are one transaction. Any exception leaves neither, so the
    route answers 500 and Stripe sends the event again. A mail goes after the commit, so none
    announces what was rolled back and a retry sends no second one."""
    if event.type not in HANDLED_EVENTS:
        return
    if not await stripe_event_repo.record(db, event_id=event.id, event_type=event.type):
        logger.info("stripe event %s (%s) was already handled", event.id, event.type)
        return

    payload = event.data.object
    grace_days = settings.billing_grace_days
    mail: BillingMail | None = None
    if event.type == _CHECKOUT_COMPLETED:
        mail = await _complete_checkout(db, stripe=stripe, checkout=payload, settings=settings)
    elif event.type in _SUBSCRIPTION_EVENTS:
        await sync_subscription(
            db, stripe=stripe, subscription_id=payload["id"], grace_days=grace_days
        )
    elif event.type in _INVOICE_EVENTS:
        # A missing `parent` raises: the endpoint is on an API version from before the field,
        # and ignoring that would drop every invoice event without a word.
        parent = payload["parent"]
        details = parent["subscription_details"] if parent is not None else None
        if details is not None:
            # A retry's failure (a higher count) says nothing about when the first charge failed.
            first_failure = event.type == "invoice.payment_failed" and payload["attempt_count"] <= 1
            await sync_subscription(
                db,
                stripe=stripe,
                subscription_id=expandable_id(details["subscription"]),
                grace_days=grace_days,
                first_failed_at=_moment(event.created) if first_failure else None,
            )
    elif event.type == "charge.refunded":
        await _end_for_charge(
            db, stripe=stripe, charge_id=payload["id"], disputed=False, grace_days=grace_days
        )
    else:
        await _end_for_charge(
            db,
            stripe=stripe,
            charge_id=expandable_id(payload["charge"]),
            disputed=True,
            grace_days=grace_days,
        )
    await db.commit()
    if mail is not None:
        await billing_mail.send(mailer, mail, event_id=event.id, settings=settings)


async def _complete_checkout(
    db: AsyncSession, *, stripe: StripeGateway, checkout: Any, settings: Settings
) -> BillingMail | None:
    """Give a completed Checkout's subscription to an account, or end it, and return the one
    mail that says which. Caller commits, then sends it.

    `checkout` is the event's own session. Who bought, and from where, is settled once a session
    completes, so unlike a subscription there is nothing newer to read from Stripe.

    Two completions racing for one new address, or one racing a signup, leave the loser with an
    `IntegrityError`. Stripe sends its event again, and that time the account is found."""
    if checkout["subscription"] is None:
        return None
    subscription_id = expandable_id(checkout["subscription"])
    customer_id = expandable_id(checkout["customer"])
    grace_days = settings.billing_grace_days
    buyer = checkout["customer_details"]
    email = buyer["email"]
    user = await _account_of_buyer(
        db, client_reference_id=checkout["client_reference_id"], email=email
    )
    mirror = None
    if user is not None:
        # Before the mirror is read, so that of two purchases for one account at once the
        # second sees what the first left.
        await user_repo.lock_and_reload(db, user)
        mirror = await subscription_repo.get_by_user_id(db, user.id)

    if buyer["address"]["country"] != SOLD_IN:
        refunded = await _undo_purchase(stripe, subscription_id)
        if user is not None:
            _keep_for_purge(user, mirror, customer_id)
        logger.info("subscription %s ended: bought outside the US", subscription_id)
        return billing_mail.us_only(email, refunded=refunded, settings=settings)

    if user is not None and mirror is not None:
        if mirror.stripe_subscription_id == subscription_id:
            # Stripe can report one completion as two events. This purchase is not a duplicate
            # of itself.
            return None
        if mirror.status not in _TERMINAL_STATUSES:
            # The mirror may not have heard of an end yet, and a buyer is about to be turned
            # away on its word.
            await apply_subscription(
                db,
                await stripe.retrieve_subscription(mirror.stripe_subscription_id),
                grace_days=grace_days,
            )
        if mirror.status not in _TERMINAL_STATUSES:
            refunded = await _undo_purchase(stripe, subscription_id)
            _keep_for_purge(user, mirror, customer_id)
            logger.info("subscription %s ended: user_id=%s has one", subscription_id, user.id)
            return billing_mail.duplicate(user, refunded=refunded, settings=settings)

    stripe_subscription = await stripe.retrieve_subscription(subscription_id)
    if user is not None and mirror is not None and _starts_a_trial(stripe_subscription):
        # The account's own subscription has ended, so it has had its trial (SB-4). A visitor's
        # Checkout always carries one: whose it is was unknown until now.
        await _undo_purchase(stripe, subscription_id, comment=_TRIAL_USED)
        _keep_for_purge(user, mirror, customer_id)
        logger.info("subscription %s ended: user_id=%s has had a trial", subscription_id, user.id)
        return billing_mail.trial_used(user, trial_days=TRIAL_DAYS, settings=settings)
    if stripe_subscription.status in _TERMINAL_STATUSES:
        # Ended by hand, or by an earlier delivery of this event that then failed. No mail here
        # would be true, and whether money is owed back is for a person to see.
        logger.error("subscription %s ended before it reached an account", subscription_id)
        if user is not None:
            _keep_for_purge(user, mirror, customer_id)
        return None
    set_password_token = None
    if user is None:
        user = await account_service.create_for_buyer(db, email=email, name=buyer["name"])
        set_password_token = await reset_service.issue_set_password(db, user=user)
    if mirror is None:
        mirror = Subscription(user_id=user.id)
    else:
        _keep_for_purge(user, mirror, mirror.stripe_customer_id)
    # One row per account: a new subscription takes the place of the ended one.
    mirror.stripe_subscription_id = subscription_id
    await _write_mirror(db, mirror, user, stripe_subscription, grace_days=grace_days)
    # After the write: both mails state the mirror's plan, price and dates.
    if set_password_token is not None:
        return billing_mail.welcome(user, mirror, token=set_password_token, settings=settings)
    return billing_mail.active(user, mirror, settings=settings)


def _starts_a_trial(subscription: StripeSubscription) -> bool:
    """Whether a purchase is in its trial, or was until `_complete_checkout` cancelled it for
    that. Read from Stripe, never from how the Checkout was opened."""
    if subscription.status == "trialing":
        return True
    details = subscription.cancellation_details
    return (
        subscription.status == "canceled" and details is not None and details.comment == _TRIAL_USED
    )


def _keep_for_purge(user: User, mirror: Subscription | None, customer_id: str) -> None:
    """Remember a Stripe customer that is no longer, or never was, the mirror's own, so that the
    purge deletes it too (SB-13). Not deleted here: its payment may still be refunded or disputed.

    An account that has never had a subscription has no row to keep it on, and a person has to
    delete it. One completion can be reported as two events, so the ID may be there already."""
    if mirror is None:
        logger.error(
            "stripe customer %s of user_id=%s will outlive the account: delete it in Stripe",
            customer_id,
            user.id,
        )
        return
    if customer_id in mirror.other_stripe_customer_ids:
        return
    mirror.other_stripe_customer_ids = [*mirror.other_stripe_customer_ids, customer_id]
    mirror.updated_at = datetime.now(UTC)


async def _account_of_buyer(
    db: AsyncSession, *, client_reference_id: str | None, email: str
) -> User | None:
    """The account that was signed in when the Checkout was opened, or else the one that holds
    the address given there (SB-8). None when there is neither."""
    if client_reference_id is not None:
        user = await user_repo.get_by_id(db, UUID(client_reference_id))
        if user is not None:
            return user
    return await user_repo.get_by_email(db, email)


async def _undo_purchase(
    stripe: StripeGateway, subscription_id: str, *, comment: str | None = None
) -> bool:
    """End a subscription we will not keep, and refund what was paid for it. Returns whether
    anything was: a purchase without a trial is charged at once. `comment` is left on the
    subscription if this is what cancels it.

    Safe to run again, because the event is redelivered if anything after this fails."""
    payment_intent_id = await stripe.latest_payment_intent_id(subscription_id)
    subscription = await stripe.retrieve_subscription(subscription_id)
    if subscription.status not in _TERMINAL_STATUSES:
        await stripe.cancel_subscription(subscription_id, prorate=False, comment=comment)
    if payment_intent_id is None:
        return False
    await stripe.refund(
        payment_intent_id=payment_intent_id, idempotency_key=f"undo-purchase-{subscription_id}"
    )
    return True


@dataclass(frozen=True, slots=True)
class EndedSubscription:
    """What a deletion request did to the account's subscription, for the mail that says so."""

    refunded_cents: int


async def end_for_deletion(
    db: AsyncSession, *, stripe: StripeGateway | None, user: User, grace_days: int
) -> EndedSubscription | None:
    """Cancel the account's subscription in Stripe now, refund the unused part of its paid period
    and apply the result (SB-13). None when there was nothing to end. Caller commits, and holds
    the account's row from here until it does.

    `StripeError` when any of it fails. The caller then writes nothing and may be asked again: a
    cancellation that went through stands, and the next call makes the refund it still owes.
    `BillingConfigurationError` for an account that has a subscription, with no Stripe key set."""
    # Before the mirror is read, so that a purchase completing now is either seen or waits.
    await user_repo.lock_and_reload(db, user)
    mirror = await subscription_repo.get_by_user_id(db, user.id)
    if mirror is None:
        return None
    was_live = mirror.status not in _TERMINAL_STATUSES
    # Read even for a mirror that says it ended: only Stripe knows of a refund still owed.
    stripe = _required(stripe)
    try:
        subscription = await stripe.retrieve_subscription(mirror.stripe_subscription_id)
    except StripeError as err:
        # Ended, and Stripe has no trace of it: nothing can be owed. For a live one, a 404 says
        # the key is another Stripe account's or mode's, and the deletion has to fail.
        if was_live or err.http_status != 404:
            raise
        return None
    if subscription.status not in _TERMINAL_STATUSES:
        refundable = _period_is_paid(subscription)
        subscription = await stripe.cancel_subscription(
            subscription.id, prorate=refundable, comment=_REFUND_OWED if refundable else None
        )
    refunded_before = refunded = 0
    details = subscription.cancellation_details
    if details is not None and details.comment == _REFUND_OWED:
        refunded_before, refunded = await _refund_unused(stripe, subscription)
    await apply_subscription(db, subscription, grace_days=grace_days)
    if not was_live and refunded == refunded_before:
        return None
    return EndedSubscription(refunded_cents=refunded)


def _period_is_paid(subscription: StripeSubscription) -> bool:
    """Whether money was taken for the current period, so that part of it can be owed back.

    Not in a trial or while past due, nor in the hour or so after a renewal, when the status is
    still "active" and the new invoice is a draft. The last payment is then for the period
    before, which was used."""
    invoice = subscription.latest_invoice
    return (
        subscription.status == "active"
        and invoice is not None
        and not isinstance(invoice, str)
        and invoice.status == "paid"
    )


async def _refund_unused(
    stripe: StripeGateway, subscription: StripeSubscription
) -> tuple[int, int]:
    """Refund what a subscription cancelled with proration leaves unused. Returns the cents
    refunded for its deletion in all, before this call and after. Refunds made by hand are not in
    either, and lower what is left of a payment.

    The amount is the credit Stripe worked out: the final invoice's negative total, plus any
    credit the customer already had, which a switch from annual to monthly leaves. It is taken
    from the latest payment first, and from earlier ones when that is not enough, as after a
    switch the other way.

    The credit stays on the Stripe customer. Nothing spends it: a later Checkout makes a new
    customer, and the purge deletes them all."""
    invoice = subscription.latest_invoice
    owed = 0
    if invoice is not None and not isinstance(invoice, str):
        owed = -(invoice.starting_balance + invoice.total)
    if owed <= 0:
        # Cancelled with proration, so there should be a credit. Nobody would ask otherwise.
        logger.error(
            "subscription %s was cancelled for a deletion and has no unused time to refund: "
            "check it in Stripe",
            subscription.id,
        )
        return 0, 0

    already = refunded = 0
    for payment in await stripe.list_payments(subscription.id):
        if refunded >= owed:
            break
        left = payment.amount
        for refund in await stripe.list_refunds(payment.payment_intent_id):
            if refund.status in _VOID_REFUND_STATUSES:
                continue
            left -= refund.amount
            marks = refund.metadata.to_dict() if refund.metadata is not None else {}
            if marks.get(_DELETION_REFUND) == subscription.id:
                already += refund.amount
                refunded += refund.amount
        amount = min(owed - refunded, left)
        if amount > 0:
            # No key of our own. Stripe answers a key it has seen with the first answer, a 500
            # included, so a named one would fail every retry for a day. The refunds just listed,
            # under the account's lock, are what keeps this from being made twice.
            await stripe.refund(
                payment_intent_id=payment.payment_intent_id,
                amount=amount,
                metadata={_DELETION_REFUND: subscription.id},
            )
            refunded += amount
    if refunded < owed:
        logger.error(
            "only %s of the %s cents unused on subscription %s could be refunded: "
            "check it in Stripe",
            refunded,
            owed,
            subscription.id,
        )
    return already, refunded


async def delete_customers(
    db: AsyncSession, *, stripe: StripeGateway | None, user_id: UUID
) -> None:
    """Delete every Stripe customer the account has had, if any, for the purge (SB-13). Stripe
    cancels whatever subscription one still has. One already gone is not an error. Any other
    failure stops here, and the next call asks for all of them again.

    `BillingConfigurationError` when there is a customer and no Stripe key is set."""
    mirror = await subscription_repo.get_by_user_id(db, user_id)
    if mirror is None:
        return
    stripe = _required(stripe)
    for customer_id in [*mirror.other_stripe_customer_ids, mirror.stripe_customer_id]:
        try:
            await stripe.delete_customer(customer_id)
        except StripeError as err:
            if err.http_status != 404:
                raise
            logger.info("stripe customer %s of user_id=%s was already gone", customer_id, user_id)


def _required(stripe: StripeGateway | None) -> StripeGateway:
    if stripe is None:
        raise BillingConfigurationError("STRIPE_SECRET_KEY is unset")
    return stripe


async def sync_subscription(
    db: AsyncSession,
    *,
    stripe: StripeGateway,
    subscription_id: str,
    grace_days: int,
    first_failed_at: datetime | None = None,
) -> None:
    """Read the subscription from Stripe and apply it. One with no mirror row is ignored.
    Caller commits, and holds the account's row from here until it does."""
    mirror = await subscription_repo.get_by_stripe_id(db, subscription_id)
    if mirror is None:
        logger.info("no account has stripe subscription %s", subscription_id)
        return
    await lock_account(db, mirror)
    await apply_subscription(
        db,
        await stripe.retrieve_subscription(subscription_id),
        grace_days=grace_days,
        first_failed_at=first_failed_at,
    )


async def list_not_ended(db: AsyncSession) -> list[str]:
    """The Stripe ID of every subscription the mirror holds as not ended, for the reconcile."""
    return await subscription_repo.list_stripe_ids(db, except_statuses=_TERMINAL_STATUSES)


async def reconcile_subscription(
    db: AsyncSession, *, stripe: StripeGateway, subscription_id: str, grace_days: int
) -> bool:
    """`sync_subscription`, saying whether it changed the date the account's access runs to
    (SB-18). Caller commits, and holds the account's row from here until it does."""
    mirror = await subscription_repo.get_by_stripe_id(db, subscription_id)
    if mirror is None:
        # Its account was deleted, or bought again, since the caller listed it.
        return False
    # Before the date is read, so that a webhook's own change is not taken for this one's.
    user = await lock_account(db, mirror)
    before = user.entitled_until
    await apply_subscription(
        db, await stripe.retrieve_subscription(subscription_id), grace_days=grace_days
    )
    if user.entitled_until == before:
        return False
    logger.warning(
        "subscription %s of user_id=%s had drifted from Stripe: access ran to %s, now to %s",
        subscription_id,
        user.id,
        before,
        user.entitled_until,
    )
    return True


async def apply_subscription(
    db: AsyncSession,
    stripe_subscription: StripeSubscription,
    *,
    grace_days: int,
    first_failed_at: datetime | None = None,
) -> None:
    """Write a subscription just read from Stripe onto its mirror row, and derive the account's
    access from it (SB-11). One with no mirror row is ignored. Caller commits.

    `first_failed_at` is when a renewal's first charge failed, for the caller that was told so."""
    mirror = await subscription_repo.get_by_stripe_id(db, stripe_subscription.id)
    if mirror is None:
        return
    user = await lock_account(db, mirror)
    await _write_mirror(
        db,
        mirror,
        user,
        stripe_subscription,
        grace_days=grace_days,
        first_failed_at=first_failed_at,
    )


async def _write_mirror(
    db: AsyncSession,
    mirror: Subscription,
    user: User,
    stripe_subscription: StripeSubscription,
    *,
    grace_days: int,
    first_failed_at: datetime | None = None,
) -> None:
    """`apply_subscription`'s write, onto a mirror row that may be new. The caller holds the
    account's row."""
    # `["items"]`, because `.items` is a method on the SDK's objects.
    item = stripe_subscription["items"].data[0]
    period_end = _moment(item.current_period_end)
    cancel_at = stripe_subscription.cancel_at
    status = stripe_subscription.status

    mirror.stripe_customer_id = expandable_id(stripe_subscription.customer)
    mirror.status = status
    mirror.plan = _PLAN_BY_INTERVAL[item.price.recurring.interval]
    mirror.current_period_end = period_end
    # A cancellation made in the portal sets `cancel_at` to the period's end and leaves the flag
    # false, on a subscription in Stripe's flexible billing mode.
    mirror.cancel_at_period_end = stripe_subscription.cancel_at_period_end or (
        cancel_at is not None and _moment(cancel_at) <= period_end
    )
    mirror.started_at = _moment(stripe_subscription.start_date)
    mirror.unit_amount = item.price.unit_amount
    trial_end = stripe_subscription.trial_end
    mirror.trial_end = _moment(trial_end) if trial_end is not None else None
    mirror.past_due_since = _past_due_since(mirror, status, first_failed_at)
    mirror.paid_until = _paid_until(mirror, stripe_subscription, grace_days=grace_days)
    # When the row last changed, not when Stripe was last read: the reconcile reads it every day.
    if db.is_modified(mirror):
        mirror.updated_at = datetime.now(UTC)
    db.add(mirror)
    await entitlement_service.recompute(db, user)
    logger.info(
        "subscription %s of user_id=%s is %s, paid until %s",
        mirror.stripe_subscription_id,
        user.id,
        status,
        mirror.paid_until,
    )


def _past_due_since(
    mirror: Subscription, status: str, first_failed_at: datetime | None
) -> datetime | None:
    """When the first charge of the current failure failed; None unless the subscription is past
    due now. The earliest heard of, because Stripe also counts as a first attempt one the
    subscriber makes by hand after the renewal's own charge failed."""
    if status != "past_due":
        return None
    known = [at for at in (mirror.past_due_since, first_failed_at) if at is not None]
    return min(known, default=None)


def _paid_until(
    mirror: Subscription, stripe_subscription: StripeSubscription, *, grace_days: int
) -> datetime | None:
    """SB-11's table. `mirror` holds the new status and dates, and still the old `paid_until`."""
    if mirror.status in _PAID_STATUSES:
        return mirror.current_period_end
    now = datetime.now(UTC)
    if mirror.status == "past_due":
        # Stripe can say "past due" before the first failure's event arrives with the time, or
        # without it ever arriving. The grace period then runs from the renewal's first charge.
        since = mirror.past_due_since or _latest_invoice_finalized_at(stripe_subscription) or now
        return since + timedelta(days=grace_days)
    if mirror.status not in _UNPAID_STATUSES:
        # A word Stripe has added since. Extending nothing leaves the access already paid for.
        logger.warning("unknown stripe subscription status %r", mirror.status)
        return mirror.paid_until
    # Now, the first time this is seen. A date already past stays, so hearing of the same end
    # again does not move it.
    return min(mirror.paid_until, now) if mirror.paid_until is not None else None


def _latest_invoice_finalized_at(stripe_subscription: StripeSubscription) -> datetime | None:
    invoice = stripe_subscription.latest_invoice
    if invoice is None or isinstance(invoice, str):
        return None
    finalized_at = invoice.status_transitions.finalized_at
    return _moment(finalized_at) if finalized_at is not None else None


async def _end_for_charge(
    db: AsyncSession, *, stripe: StripeGateway, charge_id: str, disputed: bool, grace_days: int
) -> None:
    """End the subscription a charge paid for, now, when the charge is its latest and was
    refunded in full or disputed (SB-5, SB-11).

    A partial refund, or one of an older charge, leaves the current paid period paid for."""
    charge = await stripe.retrieve_charge(charge_id)
    if not disputed and not charge.refunded:
        return
    if charge.customer is None or charge.payment_intent is None:
        return
    mirror = await subscription_repo.get_by_customer_id(db, expandable_id(charge.customer))
    if mirror is None:
        logger.info("no account has the customer of stripe charge %s", charge_id)
        return
    await lock_account(db, mirror)
    subscription_id = mirror.stripe_subscription_id
    if await stripe.latest_payment_intent_id(subscription_id) != expandable_id(
        charge.payment_intent
    ):
        logger.info("stripe charge %s is not the latest of %s", charge_id, subscription_id)
        return
    subscription = await stripe.retrieve_subscription(subscription_id)
    if subscription.status not in _TERMINAL_STATUSES:
        subscription = await stripe.cancel_subscription(subscription_id, prorate=False)
    await apply_subscription(db, subscription, grace_days=grace_days)


async def lock_account(db: AsyncSession, mirror: Subscription) -> User:
    """Hold the account's row until the transaction ends, and reload the mirror under it.

    The account and not the subscription, because `recompute` and the purge take the account's
    row first, and a second order would be a deadlock."""
    user = await db.get_one(User, mirror.user_id)
    await user_repo.lock_and_reload(db, user)
    await db.refresh(mirror)
    return user


def _moment(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, tz=UTC)
