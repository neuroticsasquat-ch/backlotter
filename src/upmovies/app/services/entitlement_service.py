"""Giving and ending comps, the audit line each one leaves (D-38), and `recompute`, which
derives the date an account's access runs to (SB-10).

Access has two sides with separate writers: the comp an admin gives here (`app.user.comp_until`)
and the subscription mirrored from Stripe (`app.subscription.paid_until`). Each writer sets its
own side and calls `recompute`, so neither can overwrite the other's.

`app/entitlements.py` is the reading half of the same seam, and deliberately separate: it is
imported by every gated route and batch pass, none of which have any business being able to
write the column."""

import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.errors import NotFound
from upmovies.app.models import User
from upmovies.app.repos import user_repo
from upmovies.billing import subscription_repo
from upmovies.billing.subscription_repo import StatusAndPlan

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Account:
    """An account as the admin page lists it: the row, and its subscription's status and
    plan if it has one."""

    user: User
    subscription: StatusAndPlan | None


async def recompute(db: AsyncSession, user: User) -> None:
    """Set `entitled_until` to the later of the account's comp and what it has paid for, or
    None when it has neither (SB-10). The only writer of the column. Caller commits.

    Call it after writing either side, in the same transaction. The account's row is locked and
    reloaded first, so of two writers racing on one account the second sees what the first
    committed instead of the copy it loaded earlier. A caller that writes `comp_until` takes
    the lock itself before writing (`_load_locked`): assigning the value a stale copy already
    holds is no change to SQLAlchemy, so the reload here would bring the other's back."""
    await user_repo.lock_and_reload(db, user)
    paid_until = await subscription_repo.get_paid_until(db, user_id=user.id)
    sides = [side for side in (user.comp_until, paid_until) if side is not None]
    user.entitled_until = max(sides, default=None)


async def list_accounts(
    db: AsyncSession, *, limit: int, offset: int, email_query: str | None = None
) -> tuple[list[Account], int]:
    """One page of accounts for the admin page, with the total the page was drawn from."""
    users, total = await user_repo.list_page(
        db, limit=limit, offset=offset, email_query=email_query
    )
    subscriptions = await subscription_repo.status_and_plan_by_user(db, [user.id for user in users])
    return [Account(user, subscriptions.get(user.id)) for user in users], total


async def grant(
    db: AsyncSession, *, user_id: UUID, comp_until: datetime, granted_by: User
) -> Account:
    """Set the date `user_id`'s comp runs to, commit, and record who did it. `NotFound` if no
    such user.

    Giving and extending are one operation because they are one write — they differ only in
    what was there before, which is why the audit line carries the previous value. `granted_by`
    is required rather than optional: a comp with no named actor is not worth logging."""
    user = await _load_locked(db, user_id)
    previous = user.comp_until
    await user_repo.set_comp_until(db, user, comp_until=comp_until)
    await recompute(db, user)
    await db.commit()
    logger.info(
        "comp granted by admin_id=%s to user_id=%s until=%s (was %s)",
        granted_by.id,
        user.id,
        comp_until.isoformat(),
        previous.isoformat() if previous else None,
    )
    return await _account(db, user)


async def revoke(db: AsyncSession, *, user_id: UUID, revoked_by: User) -> Account:
    """End `user_id`'s comp, commit, and record who did it. `NotFound` if no such user.

    Access ends too, unless a subscription still runs. Follows, settings and the iCal token
    survive, so a later comp restores the account rather than handing back an empty one (D-40).
    Setting a past date through `grant` ends a comp just as well and keeps the date — this is
    the variant for "there was never meant to be a comp here"."""
    user = await _load_locked(db, user_id)
    previous = user.comp_until
    await user_repo.set_comp_until(db, user, comp_until=None)
    await recompute(db, user)
    await db.commit()
    logger.info(
        "comp revoked by admin_id=%s from user_id=%s (was %s)",
        revoked_by.id,
        user.id,
        previous.isoformat() if previous else None,
    )
    return await _account(db, user)


async def _load_locked(db: AsyncSession, user_id: UUID) -> User:
    user = await user_repo.get_by_id(db, user_id)
    if user is None:
        raise NotFound()
    await user_repo.lock_and_reload(db, user)
    return user


async def _account(db: AsyncSession, user: User) -> Account:
    subscriptions = await subscription_repo.status_and_plan_by_user(db, [user.id])
    return Account(user, subscriptions.get(user.id))
