"""An account's sessions as its owner manages them (AM-5 to AM-7, NEU-2595).

Every function takes the caller's own session id — the cookie value — because each answer
turns on it: the list marks it `current` and puts it first, ending it is refused, and ending
"all the others" spares it. That value stays inside this module and the repo; what goes back out
names sessions only by `public_id`.
"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.errors import CurrentSession, NotFound
from upmovies.app.models import Session
from upmovies.app.repos import session_repo


async def list_live(
    db: AsyncSession, *, user_id: UUID, current_session_id: str
) -> list[tuple[Session, bool]]:
    """The account's unexpired sessions, each with whether it is the caller's: the caller's
    first, the rest by `last_seen_at` descending (AM-6)."""
    sessions = await session_repo.list_active_for_user(db, user_id)
    # A stable sort keeps the repo's last-seen order among the others.
    sessions.sort(key=lambda s: s.id != current_session_id)
    return [(s, s.id == current_session_id) for s in sessions]


async def end_one(
    db: AsyncSession, *, user_id: UUID, current_session_id: str, public_id: UUID
) -> None:
    """Delete one of the account's other sessions (AM-7).

    Raises NotFound when no unexpired session of this account has that handle — unknown,
    expired and another account's all read the same, so the answer says nothing about a
    session the caller does not own. Raises CurrentSession for the caller's own."""
    sess = await session_repo.get_active_by_public_id(db, user_id=user_id, public_id=public_id)
    if sess is None:
        raise NotFound()
    if sess.id == current_session_id:
        raise CurrentSession()
    await session_repo.delete(db, sess.id)
    await db.commit()


async def end_others(db: AsyncSession, *, user_id: UUID, current_session_id: str) -> None:
    """Delete every session of the account except the caller's (AM-7)."""
    await session_repo.delete_all_for_user_except(db, user_id, current_session_id)
    await db.commit()
