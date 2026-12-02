"""`waitlist_service` against concurrent writers (NEU-2627, WL-8).

The route tests in `tests/integration/routers/test_waitlist.py` run one request at a time. This
one runs a signup and a join for one address in two transactions at once, to show that the
address lock keeps an account's address free of a bare entry."""

import asyncio

from sqlalchemy import select, text

from upmovies.app.models import User, WaitlistEntry
from upmovies.app.services import waitlist_service


async def _a_lock_is_awaited(session) -> bool:
    waiting = await session.scalar(
        text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
    )
    await session.rollback()  # a fresh snapshot for the next poll
    return bool(waiting)


async def test_a_join_waits_for_an_uncommitted_signup_and_joins_as_its_account(
    session, session_factory
):
    """Without the lock, the join would read the address as free, because the signup's user
    row is not committed yet. It would write a bare entry beside the new account."""
    async with session_factory() as signup_db, session_factory() as join_db:
        user = User(email="race@example.com", password_hash="x", display_name="Racer")
        signup_db.add(user)
        await signup_db.flush()
        await waitlist_service.adopt_on_signup(signup_db, user_id=user.id, email=user.email)

        join = asyncio.create_task(
            waitlist_service.join_as_visitor(join_db, email="RACE@example.com")
        )
        async with asyncio.timeout(5):
            while not await _a_lock_is_awaited(session):
                await asyncio.sleep(0.01)
        assert not join.done()

        await signup_db.commit()
        await asyncio.wait_for(join, timeout=5)

    [entry] = (await session.execute(select(WaitlistEntry))).scalars().all()
    assert entry.user_id == user.id
    assert entry.email is None
