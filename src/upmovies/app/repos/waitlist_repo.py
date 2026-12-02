"""Waitlist entries (WL-7). Repo: pure DB I/O, no commits, no business rules."""

from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.models import WaitlistEntry


async def lock_address(db: AsyncSession, *, email: str) -> None:
    """Take a transaction-scoped advisory lock on `email`, released at commit or rollback.

    Lowercased before hashing, so two spellings of one CITEXT address take one lock. A hash
    collision between two addresses only makes one wait for the other, which is harmless."""
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(email.lower(), 0))))


async def ensure_bare(db: AsyncSession, *, email: str, remove_token: str) -> None:
    """A bare entry for `email`, unless one is already there.

    `ON CONFLICT DO NOTHING` on the address's key rather than a read and then an insert, so two
    joins racing on one address leave one row and neither fails. The token is spent only if
    the row is new. The conflict target is named, so a clash on any other key still raises."""
    await db.execute(
        insert(WaitlistEntry)
        .values(email=email, remove_token=remove_token)
        .on_conflict_do_nothing(constraint="uq_waitlist_entry_email")
    )


async def ensure_held(db: AsyncSession, *, user_id: UUID, remove_token: str) -> None:
    """A held entry for the account `user_id`, unless it already has one. Race-safe for
    `ensure_bare`'s reason."""
    await db.execute(
        insert(WaitlistEntry)
        .values(user_id=user_id, remove_token=remove_token)
        .on_conflict_do_nothing(constraint="uq_waitlist_entry_user_id")
    )


async def adopt_bare(db: AsyncSession, *, email: str, user_id: UUID) -> None:
    """Turn the bare entry for `email`, if there is one, into the account `user_id`'s held
    entry: `user_id` set and `email` cleared in one statement, so the row never holds both
    and the check constraint never sees a half-written row.

    The caller guarantees the account has no held entry yet, or the unique key on `user_id`
    refuses the update."""
    await db.execute(
        update(WaitlistEntry)
        .where(WaitlistEntry.email == email)
        .values(user_id=user_id, email=None)
    )


async def delete_by_remove_token(db: AsyncSession, *, remove_token: str) -> None:
    """Delete the entry, bare or held, whose remove link carries `remove_token`. A token that
    names no entry deletes nothing. The account a held entry belongs to is not touched."""
    await db.execute(delete(WaitlistEntry).where(WaitlistEntry.remove_token == remove_token))
