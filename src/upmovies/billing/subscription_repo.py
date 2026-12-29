"""Subscriptions (SB-10). Repo: pure DB I/O, no commits, no business rules."""

from collections.abc import Collection
from datetime import datetime
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.models import User
from upmovies.billing.models import Subscription


class StatusAndPlan(NamedTuple):
    status: str
    plan: str


async def get_by_stripe_id(db: AsyncSession, stripe_subscription_id: str) -> Subscription | None:
    return await db.scalar(
        select(Subscription).where(Subscription.stripe_subscription_id == stripe_subscription_id)
    )


async def get_by_customer_id(db: AsyncSession, stripe_customer_id: str) -> Subscription | None:
    return await db.scalar(
        select(Subscription).where(Subscription.stripe_customer_id == stripe_customer_id)
    )


async def get_by_user_id(db: AsyncSession, user_id: UUID) -> Subscription | None:
    """The account's subscription, ended or not; None if it has never had one."""
    return await db.scalar(select(Subscription).where(Subscription.user_id == user_id))


async def list_stripe_ids(db: AsyncSession, *, except_statuses: Collection[str]) -> list[str]:
    """The Stripe ID of every subscription whose status is not one of these, oldest first."""
    ids = await db.scalars(
        select(Subscription.stripe_subscription_id)
        .where(Subscription.status.not_in(except_statuses))
        .order_by(Subscription.created_at, Subscription.id)
    )
    return list(ids)


async def list_with_period_ending(
    db: AsyncSession, *, after: datetime, until: datetime
) -> list[tuple[Subscription, User]]:
    """Every subscription whose current period ends after `after` and no later than `until`,
    whatever its status, with its account. The soonest first."""
    rows = await db.execute(
        select(Subscription, User)
        .join(User, User.id == Subscription.user_id)
        .where(Subscription.current_period_end > after, Subscription.current_period_end <= until)
        .order_by(Subscription.current_period_end, Subscription.id)
    )
    return [(row.Subscription, row.User) for row in rows]


async def get_paid_until(db: AsyncSession, *, user_id: UUID) -> datetime | None:
    """The date the account has paid up to; None without a subscription, or with one that has
    never given access."""
    return await db.scalar(select(Subscription.paid_until).where(Subscription.user_id == user_id))


async def status_and_plan_by_user(
    db: AsyncSession, user_ids: Collection[UUID]
) -> dict[UUID, StatusAndPlan]:
    """The subscription status and plan of each of `user_ids` that has a subscription."""
    if not user_ids:
        return {}
    rows = await db.execute(
        select(Subscription.user_id, Subscription.status, Subscription.plan).where(
            Subscription.user_id.in_(user_ids)
        )
    )
    return {row.user_id: StatusAndPlan(row.status, row.plan) for row in rows}
