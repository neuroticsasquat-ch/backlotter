"""The purge pass (AM-22, ADR-0030): accounts past their date go with everything they own and
the sign-in attempts against their address; every other account, and every live session,
stays.

Every test passes the pass an explicit `now`, so which accounts are due is a property of the
test's own dates rather than of when the suite ran.
"""

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from functools import partial
from uuid import UUID

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy import func, select

from tests.fixtures.stripe.webhook import STRIPE_API
from upmovies.app import tokens
from upmovies.app.models import Follow, LoginAttempt, Session, User, UserSettings, WaitlistEntry
from upmovies.app.repos import follow_repo, session_repo, user_repo, user_settings_repo
from upmovies.app.services import purge_service
from upmovies.app.services.purge_service import PurgeResult, purge_detail
from upmovies.billing.gateway import StripeGateway
from upmovies.billing.models import Subscription
from upmovies.config import get_settings
from upmovies.ingest.models import IngestRun
from upmovies.ingest.runs import create_run

run_purge_pass = partial(purge_service.run_purge_pass, unverified_purge_days=30)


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

    async def _make(email: str, purge_after: datetime | None = None, **fields) -> User:
        user = await make_user(email=email, purge_after=purge_after, **fields)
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

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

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

    await run_purge_pass(session_factory=session_factory, run_id=run_id, stripe=None, now=now)

    assert await _count(session, LoginAttempt, LoginAttempt.email == due.email) == 0


async def test_accounts_not_yet_due_and_not_pending_are_untouched(
    session, session_factory, account, run_id, now
):
    future = await account("future@example.com", purge_after=now + timedelta(days=3))
    not_pending = await account("kept@example.com", purge_after=None)
    await account("due@example.com", purge_after=now - timedelta(seconds=1))

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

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

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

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
    real_delete = user_repo.purge_if

    async def flaky_delete(db, user_id, rule):
        if user_id == broken.id:
            raise RuntimeError("simulated purge failure")
        return await real_delete(db, user_id, rule)

    monkeypatch.setattr(user_repo, "purge_if", flaky_delete)

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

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
    real_list = user_repo.list_for_purge

    async def list_then_restore(db, rule):
        due = await real_list(db, rule)
        async with session_factory() as other:
            user = await other.get(User, restored.id)
            assert user is not None
            await user_repo.set_purge_after(other, user, None)
            await other.commit()
        return due

    monkeypatch.setattr(user_repo, "list_for_purge", list_then_restore)

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

    assert (result.accounts_purged, result.failures) == (0, 0)
    assert await _owned_rows(session, restored) == KEPT


# --- accounts never verified (FT-22) ---------------------------------------------


@pytest.fixture
def long_ago(now) -> datetime:
    """When an account past the 30 days was created."""
    return now - timedelta(days=31)


async def test_an_account_never_verified_goes_after_30_days_and_every_other_stays(
    session, session_factory, account, make_subscription, run_id, now, long_ago
):
    stale = await account("stale@example.com", created_at=long_ago)
    lapsed_comp = await account(
        "lapsed@example.com", created_at=long_ago, entitled_until=now - timedelta(days=1)
    )
    kept = [
        await account("recent@example.com", created_at=now - timedelta(days=29)),
        await account("verified@example.com", created_at=long_ago, email_verified_at=long_ago),
        await account(
            "comped@example.com", created_at=long_ago, entitled_until=now + timedelta(days=1)
        ),
        await account("admin@example.com", created_at=long_ago, is_admin=True),
    ]
    subscribed = await account("subscribed@example.com", created_at=long_ago)
    await make_subscription(subscribed, paid_until=long_ago, status="canceled")
    kept.append(subscribed)

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

    assert (result.accounts_purged, result.unverified_purged, result.failures) == (0, 2, 0)
    assert await _owned_rows(session, stale) == GONE
    assert await _owned_rows(session, lapsed_comp) == GONE
    for user in kept:
        assert await _owned_rows(session, user) == KEPT, user.email


async def test_the_detail_counts_the_unverified_accounts_removed(
    session_factory, account, run_id, now, long_ago
):
    await account("stale@example.com", created_at=long_ago)

    async def detail() -> str:
        return purge_detail(
            await run_purge_pass(
                session_factory=session_factory, run_id=run_id, stripe=None, now=now
            )
        )

    assert await detail() == "purge: 0 accounts, 1 unverified accounts, 0 sessions, 0 failed"
    assert await detail() == "purge: 0 accounts, 0 unverified accounts, 0 sessions, 0 failed"


async def test_an_unverified_account_pending_deletion_waits_for_its_own_date(
    session, session_factory, account, run_id, now, long_ago
):
    """ADR-0030: the date its owner was told is the date that holds."""
    pending = await account(
        "pending@example.com", created_at=long_ago, purge_after=now + timedelta(days=3)
    )

    early = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )
    assert (early.accounts_purged, early.unverified_purged) == (0, 0)
    assert await _owned_rows(session, pending) == KEPT

    on_its_date = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now + timedelta(days=3)
    )
    assert (on_its_date.accounts_purged, on_its_date.unverified_purged) == (1, 0)
    assert await _owned_rows(session, pending) == GONE


async def test_an_account_verified_after_selection_is_kept(
    session, session_factory, account, run_id, now, long_ago, monkeypatch
):
    user = await account("slow@example.com", created_at=long_ago)
    real_list = user_repo.list_for_purge
    selected: list[UUID] = []

    async def list_then_verify(db, rule):
        accounts = await real_list(db, rule)
        if accounts:  # the first selection, of accounts past their date, finds none
            selected.extend(user_id for user_id, _ in accounts)
            async with session_factory() as other:
                verifying = await other.get_one(User, user.id)
                await user_repo.mark_email_verified(other, verifying, verified_at=now)
                await other.commit()
        return accounts

    monkeypatch.setattr(user_repo, "list_for_purge", list_then_verify)

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

    assert selected == [user.id]
    assert (result.unverified_purged, result.failures) == (0, 0)
    assert await _owned_rows(session, user) == KEPT


# --- the waitlist, once its launch notice is sent (WL-15, SB-17) -----------------


@pytest.fixture
async def waitlist(session, now) -> None:
    """Three entries: the first notice went at `now`, another a week later, one never."""
    session.add_all(
        [
            WaitlistEntry(email="first@example.com", remove_token="a", launch_notice_sent_at=now),
            WaitlistEntry(
                email="later@example.com",
                remove_token="b",
                launch_notice_sent_at=now + timedelta(days=7),
            ),
            WaitlistEntry(email="unsent@example.com", remove_token="c"),
        ]
    )
    await session.commit()


@pytest.mark.parametrize(("days", "left"), [(29, 3), (30, 0)])
async def test_the_whole_waitlist_goes_30_days_after_the_first_notice(
    session, session_factory, waitlist, run_id, now, days, left
):
    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now + timedelta(days=days)
    )

    assert await _count(session, WaitlistEntry) == left
    assert result.waitlist_entries_deleted == 3 - left


async def test_the_last_daily_run_inside_the_30_days_empties_the_waitlist(
    session, session_factory, waitlist, run_id, now
):
    """The privacy policy says *within* 30 days, and the next run would be past them."""
    last_run = now + timedelta(days=29, hours=11)

    await run_purge_pass(session_factory=session_factory, run_id=run_id, stripe=None, now=last_run)

    assert await _count(session, WaitlistEntry) == 0


async def test_a_waitlist_not_yet_notified_is_kept_however_old(
    session, session_factory, run_id, now
):
    session.add(
        WaitlistEntry(
            email="patient@example.com", remove_token="a", created_at=now - timedelta(days=400)
        )
    )
    await session.commit()

    await run_purge_pass(session_factory=session_factory, run_id=run_id, stripe=None, now=now)

    assert await _count(session, WaitlistEntry) == 1


# --- the Stripe customer (SB-13) ------------------------------------------------


@pytest.fixture
async def gateway(monkeypatch) -> AsyncIterator[StripeGateway]:
    monkeypatch.setattr("upmovies.billing.gateway.MAX_NETWORK_RETRIES", 0)
    settings = get_settings().model_copy(
        update={"stripe_secret_key": SecretStr("stripe-key-under-test")}
    )
    async with StripeGateway(settings) as gateway:
        yield gateway


@pytest.fixture
def stripe_api() -> Iterator[respx.MockRouter]:
    """Stripe's API. Any call a test does not mock fails it."""
    with respx.mock(base_url=STRIPE_API, assert_all_called=False) as router:
        yield router


@pytest.fixture
async def former_subscriber(account, make_subscription, now) -> tuple[User, Subscription]:
    """An account due for purge, whose subscription ended when it asked to be deleted."""
    user = await account("due@example.com", purge_after=now - timedelta(hours=1))
    ended = now - timedelta(days=14)
    return user, await make_subscription(user, paid_until=ended, status="canceled")


GONE_IN_STRIPE = httpx.Response(
    404, json={"error": {"type": "invalid_request_error", "code": "resource_missing"}}
)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(httpx.Response(200, json={"object": "customer", "deleted": True}), id="there"),
        pytest.param(GONE_IN_STRIPE, id="already gone"),
    ],
)
async def test_the_stripe_customer_goes_before_the_account(
    session, session_factory, former_subscriber, run_id, now, gateway, stripe_api, answer
):
    user, subscription = former_subscriber
    accounts_left: list[int] = []

    async def delete(_: httpx.Request) -> httpx.Response:
        async with session_factory() as other:
            accounts_left.append(await _count(other, User, User.id == user.id))
        return answer

    stripe_api.delete(f"/customers/{subscription.stripe_customer_id}").mock(side_effect=delete)

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=gateway, now=now
    )

    assert accounts_left == [1]
    assert (result.accounts_purged, result.failures) == (1, 0)
    assert await _owned_rows(session, user) == GONE


async def test_an_account_whose_customer_cannot_be_deleted_is_kept_and_fails_the_run(
    session, session_factory, account, former_subscriber, run_id, now, gateway, stripe_api
):
    """With the row gone, nothing would remember which customer to delete."""
    user, _ = former_subscriber
    never_subscribed = await account("other@example.com", purge_after=now - timedelta(minutes=1))
    stripe_api.delete(path__startswith="/v1/customers/").respond(500, json={"error": {}})

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=gateway, now=now
    )

    assert (result.accounts_purged, result.failures) == (1, 1)
    assert await _owned_rows(session, user) == KEPT
    assert await _owned_rows(session, never_subscribed) == GONE


async def test_every_customer_the_account_had_goes_and_one_failure_keeps_them_all_to_retry(
    session, session_factory, former_subscriber, run_id, now, gateway, stripe_api
):
    """NEU-3443. The first customer is already gone, which stops nothing. The second fails once,
    so the account stays and the next run asks for each of them again."""
    user, subscription = former_subscriber
    customers = ["cus_first", "cus_duplicate", subscription.stripe_customer_id]
    subscription.other_stripe_customer_ids = customers[:2]
    await session.commit()
    there = httpx.Response(200, json={"object": "customer", "deleted": True})
    asked: list[str] = []
    answers = {
        "cus_first": [GONE_IN_STRIPE, GONE_IN_STRIPE],
        "cus_duplicate": [httpx.Response(500, json={"error": {}}), there],
        subscription.stripe_customer_id: [there],
    }

    def delete(_: httpx.Request, id: str) -> httpx.Response:
        asked.append(id)
        return answers[id].pop(0)

    stripe_api.delete(path__regex=r"/customers/(?P<id>\w+)$").mock(side_effect=delete)

    async def purge() -> PurgeResult:
        return await run_purge_pass(
            session_factory=session_factory, run_id=run_id, stripe=gateway, now=now
        )

    failed = await purge()
    assert (failed.accounts_purged, failed.failures) == (0, 1)
    assert await _owned_rows(session, user) == KEPT

    asked.clear()
    retried = await purge()
    assert (retried.accounts_purged, retried.failures) == (1, 0)
    assert sorted(asked) == sorted(customers)
    assert await _owned_rows(session, user) == GONE


async def test_without_a_stripe_key_only_an_account_with_a_customer_fails(
    session, session_factory, account, former_subscriber, run_id, now
):
    user, _ = former_subscriber
    never_subscribed = await account("other@example.com", purge_after=now - timedelta(minutes=1))

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=None, now=now
    )

    assert (result.accounts_purged, result.failures) == (1, 1)
    assert await _owned_rows(session, user) == KEPT
    assert await _owned_rows(session, never_subscribed) == GONE


async def test_an_account_restored_after_selection_keeps_its_customer(
    session, session_factory, former_subscriber, run_id, now, gateway, stripe_api, monkeypatch
):
    user, _ = former_subscriber
    delete = stripe_api.delete(path__startswith="/v1/customers/").respond(200, json={})
    real_list = user_repo.list_for_purge

    async def list_then_restore(db, rule):
        due = await real_list(db, rule)
        async with session_factory() as other:
            restored = await other.get_one(User, user.id)
            await user_repo.set_purge_after(other, restored, None)
            await other.commit()
        return due

    monkeypatch.setattr(user_repo, "list_for_purge", list_then_restore)

    result = await run_purge_pass(
        session_factory=session_factory, run_id=run_id, stripe=gateway, now=now
    )

    assert (result.accounts_purged, result.failures) == (0, 0)
    assert not delete.called
    assert await _owned_rows(session, user) == KEPT


def test_the_detail_line():
    assert (
        purge_detail(PurgeResult(accounts_purged=2, sessions_deleted=5, failures=1))
        == "purge: 2 accounts, 0 unverified accounts, 5 sessions, 1 failed"
    )
    assert (
        purge_detail(PurgeResult(sessions_deleted=5, waitlist_entries_deleted=7))
        == "purge: 0 accounts, 0 unverified accounts, 5 sessions, 7 waitlist entries, 0 failed"
    )
