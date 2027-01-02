from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from httpx import Request as HRequest
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app import passwords, tokens
from upmovies.app.models import User
from upmovies.app.repos import invite_repo, session_repo
from upmovies.billing.models import Subscription
from upmovies.main import app


@pytest.fixture
async def make_invite(session: AsyncSession):
    async def _make(*, email_hint: str | None = None) -> str:
        code = tokens.new_session_id()
        await invite_repo.create(session, code=code, email_hint=email_hint)
        await session.commit()
        return code

    return _make


@pytest.fixture
async def make_user(session: AsyncSession):
    async def _make(
        email: str = "user@example.com",
        password: str = "hunter2hunter2",
        display_name: str = "Test User",
        is_admin: bool = False,
        entitled_until: datetime | None = None,
        email_verified_at: datetime | None = None,
        purge_after: datetime | None = None,
        created_at: datetime | None = None,
    ) -> User:
        user = User(
            email=email,
            password_hash=passwords.hash_password(password),
            display_name=display_name,
            is_admin=is_admin,
            # Both, as `recompute` leaves a comped account with no subscription.
            comp_until=entitled_until,
            entitled_until=entitled_until,
            email_verified_at=email_verified_at,
            purge_after=purge_after,
        )
        if created_at is not None:
            user.created_at = created_at
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user

    return _make


@pytest.fixture
async def make_subscription(session: AsyncSession):
    """A subscription on `user`'s account. Leaves `entitled_until` alone: deriving it is what
    the callers test."""

    async def _make(
        user: User, *, paid_until: datetime | None, status: str = "active", plan: str = "monthly"
    ) -> Subscription:
        subscription = Subscription(
            user_id=user.id,
            stripe_customer_id=f"cus_{user.id.hex}",
            stripe_subscription_id=f"sub_{user.id.hex}",
            status=status,
            plan=plan,
            current_period_end=datetime(2099, 1, 1, tzinfo=UTC),
            paid_until=paid_until,
        )
        session.add(subscription)
        await session.commit()
        return subscription

    return _make


async def _build_authed_client(session: AsyncSession, user: User) -> AsyncClient:
    sess_id = tokens.new_session_id()
    await session_repo.create(
        session, session_id=sess_id, user_id=user.id, ttl_days=30, user_agent=None, ip=None
    )
    csrf = tokens.new_csrf_token()
    await session.commit()

    async def _inject_cookies(request: HRequest) -> None:
        request.headers["cookie"] = f"upmovies_session={sess_id}; csrf_token={csrf}"

    client = AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-CSRF-Token": csrf},
        event_hooks={"request": [_inject_cookies]},
    )
    client.user = user  # type: ignore[attr-defined]
    return client


@pytest.fixture
async def authed_client(session: AsyncSession, make_user) -> AsyncIterator[AsyncClient]:
    user = await make_user()
    async with await _build_authed_client(session, user) as c:
        yield c


@pytest.fixture
async def admin_authed_client(session: AsyncSession, make_user) -> AsyncIterator[AsyncClient]:
    user = await make_user(email="admin@example.com", is_admin=True)
    async with await _build_authed_client(session, user) as c:
        yield c


# Access that outlives the suite. The locked features' routes need a signed-in account that is
# entitled, and `authed_client` deliberately is not: an account starts free and unverified, and
# a fixture that quietly made every test user entitled would hide a route that forgot its gate.
ENTITLED_UNTIL = datetime(2099, 1, 1, tzinfo=UTC)

# When the two accounts below confirmed their address. Following needs one (FT-4), so the
# clients most tests follow through are verified; `authed_client` is the unverified account.
VERIFIED_AT = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
async def entitled_client(session: AsyncSession, make_user) -> AsyncIterator[AsyncClient]:
    user = await make_user(
        email="entitled@example.com", entitled_until=ENTITLED_UNTIL, email_verified_at=VERIFIED_AT
    )
    async with await _build_authed_client(session, user) as c:
        yield c


@pytest.fixture
async def free_client(session: AsyncSession, make_user) -> AsyncIterator[AsyncClient]:
    """A verified free account (FT-1): it follows up to the follow limit and reads its own
    feed, calendar and settings."""
    user = await make_user(email="free@example.com", email_verified_at=VERIFIED_AT)
    async with await _build_authed_client(session, user) as c:
        yield c
