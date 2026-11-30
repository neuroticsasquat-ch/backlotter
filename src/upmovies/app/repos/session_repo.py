from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete as sa_delete
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.models import Session


async def create(
    db: AsyncSession,
    *,
    session_id: str,
    user_id: UUID,
    ttl_days: int,
    user_agent: str | None,
    ip: str | None,
) -> None:
    """Insert a new session row. Caller is responsible for committing."""
    expires_at = datetime.now(UTC) + timedelta(days=ttl_days)
    db.add(
        Session(
            id=session_id,
            user_id=user_id,
            expires_at=expires_at,
            user_agent=user_agent,
            ip=ip,
        )
    )


async def get_active(db: AsyncSession, session_id: str) -> Session | None:
    """Return the session row only if it exists and has not expired."""
    now = datetime.now(UTC)
    result = await db.execute(
        select(Session).where(Session.id == session_id, Session.expires_at > now)
    )
    return result.scalar_one_or_none()


async def touch(db: AsyncSession, session_id: str) -> None:
    """Bump last_seen_at to now."""
    await db.execute(
        update(Session).where(Session.id == session_id).values(last_seen_at=datetime.now(UTC))
    )


async def delete(db: AsyncSession, session_id: str) -> None:
    await db.execute(sa_delete(Session).where(Session.id == session_id))


async def delete_expired(db: AsyncSession, *, now: datetime) -> int:
    """Delete every session past its `expires_at` at `now`, whoever it belongs to, and return
    how many went (AM-22). `get_active` already refuses them; this is what stops their IP and
    user agent from being kept for as long as the account. Caller commits."""
    result = await db.execute(
        sa_delete(Session).where(Session.expires_at <= now).returning(Session.id)
    )
    return len(result.all())


async def delete_all_for_user(db: AsyncSession, user_id: UUID) -> None:
    await db.execute(sa_delete(Session).where(Session.user_id == user_id))


async def list_active_for_user(db: AsyncSession, user_id: UUID) -> list[Session]:
    """The account's unexpired sessions, most recently seen first."""
    now = datetime.now(UTC)
    result = await db.execute(
        select(Session)
        .where(Session.user_id == user_id, Session.expires_at > now)
        .order_by(Session.last_seen_at.desc(), Session.created_at.desc())
    )
    return list(result.scalars().all())


async def get_active_by_public_id(
    db: AsyncSession, *, user_id: UUID, public_id: UUID
) -> Session | None:
    """The account's unexpired session with this public handle, or None. Scoped to the account,
    so another account's session reads as absent."""
    now = datetime.now(UTC)
    result = await db.execute(
        select(Session).where(
            Session.public_id == public_id,
            Session.user_id == user_id,
            Session.expires_at > now,
        )
    )
    return result.scalar_one_or_none()


async def delete_all_for_user_except(db: AsyncSession, user_id: UUID, keep_session_id: str) -> None:
    await db.execute(
        sa_delete(Session).where(Session.user_id == user_id, Session.id != keep_session_id)
    )
