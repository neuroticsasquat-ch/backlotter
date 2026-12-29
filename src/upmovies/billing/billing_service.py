"""What a Stripe subscription means for an account's access (SB-11), the webhook's events, and
who may open a Checkout or portal session.

`apply_subscription` is the one writer of the mirror's status and dates. Everything that hears
from Stripe goes through it with a subscription **just read from Stripe**, never with an event's
payload: Stripe does not deliver events in order, and a payload is as old as its event.

The account's row is locked before that read (`sync_subscription`). Two events for one
subscription can be handled at once, and without the lock the one that read first could write
last, leaving the older state in the mirror."""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.errors import AlreadySubscribed, NotFound
from upmovies.app.models import User
from upmovies.app.repos import user_repo
from upmovies.app.services import entitlement_service
from upmovies.billing import stripe_event_repo, subscription_repo
from upmovies.billing.gateway import (
    Event,
    Plan,
    StripeGateway,
    StripeSubscription,
    expandable_id,
)
from upmovies.billing.models import Subscription
from upmovies.config import Settings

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

_SUBSCRIPTION_EVENTS = frozenset(
    {
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    }
)
_INVOICE_EVENTS = frozenset({"invoice.paid", "invoice.payment_failed"})
HANDLED_EVENTS = (
    _SUBSCRIPTION_EVENTS | _INVOICE_EVENTS | {"charge.refunded", "charge.dispute.created"}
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
    return await stripe.create_checkout_session(
        plan=plan,
        success_url=_site_url(settings, "/subscribe/done"),
        cancel_url=_site_url(settings, "/subscribe"),
        client_reference_id=str(user.id) if user is not None else None,
        customer_email=user.email if user is not None else None,
        trial_days=TRIAL_DAYS if subscription is None else None,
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
    db: AsyncSession, *, stripe: StripeGateway, event: Event, grace_days: int
) -> None:
    """Act on a verified webhook event and commit, once per event ID.

    The ID and the event's effects are one transaction. Any exception leaves neither, so the
    route answers 500 and Stripe sends the event again."""
    if event.type not in HANDLED_EVENTS:
        return
    if not await stripe_event_repo.record(db, event_id=event.id, event_type=event.type):
        logger.info("stripe event %s (%s) was already handled", event.id, event.type)
        return

    payload = event.data.object
    if event.type in _SUBSCRIPTION_EVENTS:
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
    await _lock_account(db, mirror)
    await apply_subscription(
        db,
        await stripe.retrieve_subscription(subscription_id),
        grace_days=grace_days,
        first_failed_at=first_failed_at,
    )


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
    user = await _lock_account(db, mirror)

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
    trial_end = stripe_subscription.trial_end
    mirror.trial_end = _moment(trial_end) if trial_end is not None else None
    mirror.past_due_since = _past_due_since(mirror, status, first_failed_at)
    mirror.paid_until = _paid_until(mirror, stripe_subscription, grace_days=grace_days)
    mirror.updated_at = datetime.now(UTC)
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
    await _lock_account(db, mirror)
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


async def _lock_account(db: AsyncSession, mirror: Subscription) -> User:
    """Hold the account's row until the transaction ends, and reload the mirror under it.

    The account and not the subscription, because `recompute` and the purge take the account's
    row first, and a second order would be a deadlock."""
    user = await db.get_one(User, mirror.user_id)
    await user_repo.lock_and_reload(db, user)
    await db.refresh(mirror)
    return user


def _moment(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, tz=UTC)
