"""Subscriptions (SB-10). Repo: pure DB I/O, no commits, no business rules."""

from collections.abc import Collection
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.billing.models import Subscription


async def get_paid_until(db: AsyncSession, *, user_id: UUID) -> datetime | None:
    """The date the account has paid up to; None without a subscription, or with one that has
    never given access."""
    return await db.scalar(select(Subscription.paid_until).where(Subscription.user_id == user_id))


async def statuses_by_user(db: AsyncSession, user_ids: Collection[UUID]) -> dict[UUID, str]:
    """The subscription status of each of `user_ids` that has a subscription."""
    if not user_ids:
        return {}
    rows = await db.execute(
        select(Subscription.user_id, Subscription.status).where(Subscription.user_id.in_(user_ids))
    )
    return {row.user_id: row.status for row in rows}
