"""The purge pass (AM-22, ADR-0030): accounts past their date go with everything they own and
the sign-in attempts against their address; every other account, and every live session,
stays.

Every test passes the pass an explicit `now`, so which accounts are due is a property of the
test's own dates rather than of when the suite ran.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import func, select

from upmovies.app import tokens
from upmovies.app.models import Follow, LoginAttempt, Session, User, UserSettings, WaitlistEntry
from upmovies.app.repos import follow_repo, session_repo, user_repo, user_settings_repo
from upmovies.app.services.purge_service import PurgeResult, purge_detail, run_purge_pass
from upmovies.ingest.models import IngestRun
from upmovies.ingest.runs import create_run


@pytest.fixture
def now() -> datetime:
    return datetime.now(UTC)


@pytest.fixture
async def run_id(session) -> UUID:
    rid = await create_run(session, kind="purge")
    await session.commit()
    return rid


@pytest.fixture
def account(session, make_user):
    """An account that owns one of everything the cascade has to take — a follow, a settings
    row, a live session and a held waitlist entry (WL-23) — plus a failed sign-in against its
    address."""

    async def _make(email: str, purge_after: datetime | None) -> User:
        user = await make_user(email=email, purge_after=purge_after)
        await follow_repo.create(
            session, user_id=user.id, entity_type="person", entity_id="12", source="manual"
        )
        await user_settings_repo.create_if_absent(
            session,
            user_id=user.id,
            ical_token=tokens.new_session_id(),
            unsubscribe_token=tokens.new_session_id(),
        )
        await session_repo.create(
            session,
            session_id=tokens.new_session_id(),
            user_id=user.id,
            ttl_days=30,
            user_agent="test",
            ip="203.0.113.7",
        )
        session.add(LoginAttempt(email=email, ip="203.0.113.7"))
        session.add(WaitlistEntry(user_id=user.id, remove_token=tokens.new_waitlist_remove_token()))
        await session.commit()
        return user

    return _make


async def _count(session, model, *where) -> int:
    return (
        await session.execute(select(func.count()).select_from(model).where(*where))
    ).scalar_one()


async def _owned_rows(session, user: User) -> dict[str, int]:
    return {
        "user": await _count(session, User, User.id == user.id),
        "follow": await _count(session, Follow, Follow.user_id == user.id),
        "settings": await _count(session, UserSettings, UserSettings.user_id == user.id),
        "session": await _count(session, Session, Session.user_id == user.id),
        "login_attempt": await _count(session, LoginAttempt, LoginAttempt.email == user.email),
        "waitlist": await _count(session, WaitlistEntry, WaitlistEntry.user_id == user.id),
    }


GONE = {"user": 0, "follow": 0, "settings": 0, "session": 0, "login_attempt": 0, "waitlist": 0}
KEPT = {"user": 1, "follow": 1, "settings": 1, "session": 1, "login_attempt": 1, "waitlist": 1}


async def test_an_account_past_its_date_goes_with_everything_it_owns(
    session, session_factory, account, run_id, now
):
    due = await account("due@example.com", purge_after=now - timedelta(hours=1))

    result = await run_purge_pass(session_factory=session_factory, run_id=run_id, now=now)

    assert result.accounts_purged == 1
    assert result.failures == 0
    assert await _owned_rows(session, due) == GONE


async def test_sign_in_attempts_go_whatever_the_case_of_the_address(
    session, session_factory, account, run_id, now
):
    """`login_attempt.email` is citext, as `user.email` is, so an attempt typed in another case
    is the same address and goes with the account."""
    due = await account("due@example.com", purge_after=now - timedelta(hours=1))
    session.add(LoginAttempt(email="DUE@Example.com", ip=None))
    await session.commit()

    await run_purge_pass(session_factory=session_factory, run_id=run_id, now=now)

    assert await _count(session, LoginAttempt, LoginAttempt.email == due.email) == 0


async def test_accounts_not_yet_due_and_not_pending_are_untouched(
    session, session_factory, account, run_id, now
):
    future = await account("future@example.com", purge_after=now + timedelta(days=3))
    not_pending = await account("kept@example.com", purge_after=None)
    await account("due@example.com", purge_after=now - timedelta(seconds=1))

    result = await run_purge_pass(session_factory=session_factory, run_id=run_id, now=now)

    assert result.accounts_purged == 1
    assert await _owned_rows(session, future) == KEPT
    assert await _owned_rows(session, not_pending) == KEPT


async def test_expired_sessions_go_and_live_ones_stay(
    session, session_factory, make_user, run_id, now
):
    user = await make_user(email="reader@example.com")
    session.add_all(
        [
            Session(id="expired", user_id=user.id, expires_at=now - timedelta(minutes=1)),
            Session(id="live", user_id=user.id, expires_at=now + timedelta(days=1)),
        ]
    )
    await session.commit()

    result = await run_purge_pass(session_factory=session_factory, run_id=run_id, now=now)

    assert result.sessions_deleted == 1
    remaining = (await session.execute(select(Session.id))).scalars().all()
    assert remaining == ["live"]
    assert await _count(session, User, User.id == user.id) == 1


async def test_one_account_failing_does_not_keep_the_others(
    session, session_factory, account, run_id, now, monkeypatch
):
    first = await account("first@example.com", purge_after=now - timedelta(days=2))
    broken = await account("broken@example.com", purge_after=now - timedelta(days=1))
    last = await account("last@example.com", purge_after=now - timedelta(hours=1))
    real_delete = user_repo.purge_if_due

    async def flaky_delete(db, user_id, *, now):
        if user_id == broken.id:
            raise RuntimeError("simulated purge failure")
        return await real_delete(db, user_id, now=now)

    monkeypatch.setattr(user_repo, "purge_if_due", flaky_delete)

    result = await run_purge_pass(session_factory=session_factory, run_id=run_id, now=now)

    assert result.accounts_purged == 2
    assert result.failures == 1
    assert result.error == "1 account(s) failed to purge"
    assert await _owned_rows(session, first) == GONE
    assert await _owned_rows(session, last) == GONE
    assert await _owned_rows(session, broken) == KEPT
    run = (
        await session.execute(
            select(IngestRun).where(IngestRun.id == run_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()
    assert (run.items_processed, run.items_failed) == (2, 1)


async def test_an_account_restored_after_selection_is_kept(
    session, session_factory, account, run_id, now, monkeypatch
):
    """The delete re-checks the date, so a restore that lands between the pass's selection
    and its delete wins — and the account counts as neither purged nor failed."""
    restored = await account("restored@example.com", purge_after=now - timedelta(hours=1))
    real_list = user_repo.list_due_for_purge

    async def list_then_restore(db, *, now):
        due = await real_list(db, now=now)
        async with session_factory() as other:
            user = await other.get(User, restored.id)
            assert user is not None
            await user_repo.set_purge_after(other, user, None)
            await other.commit()
        return due

    monkeypatch.setattr(user_repo, "list_due_for_purge", list_then_restore)

    result = await run_purge_pass(session_factory=session_factory, run_id=run_id, now=now)

    assert (result.accounts_purged, result.failures) == (0, 0)
    assert await _owned_rows(session, restored) == KEPT


def test_the_detail_line():
    assert (
        purge_detail(PurgeResult(accounts_purged=2, sessions_deleted=5, failures=1))
        == "purge: 2 accounts, 5 sessions, 1 failed"
    )
