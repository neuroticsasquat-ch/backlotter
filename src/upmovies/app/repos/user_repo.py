from datetime import datetime
from uuid import UUID

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.deletion import due_for_purge_clause
from upmovies.app.models import User
from upmovies.app.onboarding import not_onboarded_clause


async def create(
    db: AsyncSession,
    *,
    email: str,
    password_hash: str,
    display_name: str,
) -> User:
    """Add a new user row and flush so that generated fields (id, created_at)
    are populated. Caller is responsible for committing."""
    user = User(email=email, password_hash=password_hash, display_name=display_name)
    db.add(user)
    await db.flush()
    return user


async def get_by_id(db: AsyncSession, user_id: UUID) -> User | None:
    return await db.get(User, user_id)


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == email))
    return result.scalar_one_or_none()


async def list_due_for_purge(db: AsyncSession, *, now: datetime) -> list[tuple[UUID, str]]:
    """`(id, email)` of every account whose purge date has passed at `now`, oldest date first
    (AM-22)."""
    result = await db.execute(
        select(User.id, User.email).where(due_for_purge_clause(now)).order_by(User.purge_after)
    )
    return [(row.id, row.email) for row in result]


async def lock_if_due(db: AsyncSession, user_id: UUID, *, now: datetime) -> bool:
    """Hold the account's row until the caller's transaction ends, if it is still due for purge at
    `now`. False, holding nothing, when it is not. The lock is `lock_and_reload`'s."""
    found = await db.scalar(
        select(User.id)
        .where(User.id == user_id, due_for_purge_clause(now))
        .with_for_update(key_share=True)
    )
    return found is not None


async def purge_if_due(db: AsyncSession, user_id: UUID, *, now: datetime) -> bool:
    """Delete the account, and through the cascade everything it owns, only if it is still due
    for purge at `now`. False when it is not: restored since it was selected, or already gone.

    The condition is in the `DELETE` itself rather than in a read before it, so a restore that
    commits between the purge task's selection and this statement wins: Postgres re-checks the
    `WHERE` against the row the restore wrote. Caller commits."""
    result = await db.execute(
        sa_delete(User).where(User.id == user_id, due_for_purge_clause(now)).returning(User.id)
    )
    return result.scalar_one_or_none() is not None


async def update_password_hash(db: AsyncSession, user: User, new_hash: str) -> None:
    """Set the password_hash attribute on the loaded model. Caller commits."""
    user.password_hash = new_hash


async def update_display_name(db: AsyncSession, user: User, display_name: str) -> None:
    """Set the display_name attribute on the loaded model. Caller commits."""
    user.display_name = display_name


async def mark_onboarded(db: AsyncSession, user_id: UUID, onboarded_at: datetime) -> None:
    """Mark the account as having finished onboarding (IO-8), only if it is not already: the
    condition is in the UPDATE, so two requests racing on a fresh account keep the first date
    rather than each writing its own. Caller commits."""
    await db.execute(
        update(User)
        .where(User.id == user_id, not_onboarded_clause())
        .values(onboarded_at=onboarded_at)
    )


async def set_purge_after(db: AsyncSession, user: User, purge_after: datetime | None) -> None:
    """Put the account pending deletion (a date) or take it out (None) on the loaded model
    (AM-13). Caller commits."""
    user.purge_after = purge_after


async def mark_email_verified(db: AsyncSession, user: User, *, verified_at: datetime) -> None:
    """Stamp the address as confirmed on the loaded model. Caller commits."""
    user.email_verified_at = verified_at


async def update_email(db: AsyncSession, user: User, *, email: str, verified_at: datetime) -> None:
    """Move the account to `email` and stamp it confirmed, on the loaded model. Caller commits.

    The two writes are one call because there is no case for either alone: the only way an
    address changes is by the new one proving control of itself, so a changed address is a
    verified address by construction. Splitting them would make "set the email without
    verifying it" expressible, and the M1 contract has no such state."""
    user.email = email
    user.email_verified_at = verified_at


async def list_page(
    db: AsyncSession, *, limit: int, offset: int, email_query: str | None = None
) -> tuple[list[User], int]:
    """One page of accounts, newest first, with the total the page was drawn from.

    The total comes back alongside the rows because the admin grant page (NEU-1392) needs to
    know whether there is a next page, and a search over an unknown number of accounts cannot
    be paged from the row count alone.

    `email_query` is a case-insensitive substring match. `email` is CITEXT, so `contains`
    already compares case-insensitively without a `lower()` on either side. `autoescape` is on
    because the value comes from a search box: a `%` or `_` typed into it is a character
    someone is looking for in an address, not a wildcard they meant to write."""
    filters = []
    if email_query:
        filters.append(User.email.contains(email_query, autoescape=True))

    total = await db.scalar(select(func.count()).select_from(User).where(*filters))
    rows = await db.execute(
        select(User)
        .where(*filters)
        .order_by(User.created_at.desc(), User.id)
        .limit(limit)
        .offset(offset)
    )
    return list(rows.scalars()), total or 0


async def set_comp_until(db: AsyncSession, user: User, *, comp_until: datetime | None) -> None:
    """Give, extend, or end this account's comp, on the loaded model. Caller recomputes
    `entitled_until` (`entitlement_service.recompute`) and commits.

    One setter for all three because they are one write: giving and extending differ only in
    what was there before, and ending is `None` (D-38). Deliberately touches nothing else:
    follows, settings and the iCal token survive, so a later comp restores the account exactly
    as it was (D-40)."""
    user.comp_until = comp_until


async def lock_and_reload(db: AsyncSession, user: User) -> None:
    """Hold the account's row until the caller's transaction ends, and reload the loaded model
    from it. Flushes first, so nothing pending on the model is lost to the reload.

    `FOR NO KEY UPDATE`, the lock a plain update of the row takes, and not `FOR UPDATE`: that
    one also waits for every transaction that has inserted a row referencing the account, and
    two of those locking the same account would deadlock."""
    await db.flush()
    await db.refresh(user, with_for_update={"key_share": True})
