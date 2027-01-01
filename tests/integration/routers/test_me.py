"""Integration tests for me routes."""

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException, Request, Response
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from tests.fixtures.users import ENTITLED_UNTIL
from upmovies.app.dto import AccountDeleteRequest
from upmovies.app.models import User
from upmovies.config import get_settings
from upmovies.main import app
from upmovies.routers import me as me_router


def _request(*, cookies: dict[str, str] | None = None) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if cookies:
        headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": headers,
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
    }
    return Request(scope)


# ---------------------------------------------------------------------------
# Route-level tests (via ASGITransport)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_me_returns_current_user(authed_client):
    r = await authed_client.get("/me")
    assert r.status_code == 200
    assert r.json()["email"] == "user@example.com"


@pytest.mark.asyncio
async def test_me_includes_is_admin_false_for_regular_user(authed_client):
    r = await authed_client.get("/me")
    assert r.status_code == 200
    assert r.json()["is_admin"] is False


@pytest.mark.asyncio
async def test_me_includes_is_admin_true_for_admin_user(admin_authed_client):
    r = await admin_authed_client.get("/me")
    assert r.status_code == 200
    assert r.json()["is_admin"] is True


@pytest.mark.asyncio
async def test_me_returns_401_when_no_session():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        r = await c.get("/me")
    assert r.status_code == 401
    assert r.json()["detail"] == "auth_required"


async def test_me_answers_the_follow_limit_for_a_free_account(free_client):
    """FT-3: the site reads the limit from the account and never types it."""
    r = await free_client.get("/me")

    assert r.json()["entitled"] is False
    assert r.json()["follow_limit"] == 5


async def test_me_answers_no_follow_limit_for_an_entitled_account(entitled_client):
    r = await entitled_client.get("/me")

    assert r.json()["entitled"] is True
    assert r.json()["follow_limit"] is None


@pytest.mark.asyncio
async def test_delete_me_requires_password(authed_client):
    r = await authed_client.request(
        "DELETE",
        "/me",
        json={"password": "wrong"},
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_delete_me_requests_deletion_and_keeps_the_account(authed_client, session):
    user_id = authed_client.user.id  # type: ignore[attr-defined]
    r = await authed_client.request(
        "DELETE",
        "/me",
        json={"password": "hunter2hunter2"},
    )
    assert r.status_code == 200
    assert "purge_after" in r.json()
    found = (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    assert found is not None


@pytest.mark.asyncio
async def test_delete_me_requires_csrf(session, make_user):
    from upmovies.app import tokens
    from upmovies.app.repos import session_repo

    user = await make_user(email="nocsrf@example.com")
    sess_id = tokens.new_session_id()
    await session_repo.create(
        session, session_id=sess_id, user_id=user.id, ttl_days=30, user_agent=None, ip=None
    )
    await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        c.cookies.set("upmovies_session", sess_id, domain="test")
        r = await c.request("DELETE", "/me", json={"password": "hunter2hunter2"})
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Direct route handler tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_me_route_raises_401_on_wrong_password(session, make_user):
    user = await make_user(email="dm-rt@example.com", password="hunter2hunter2")
    payload = AccountDeleteRequest(password="wrong")
    with pytest.raises(HTTPException) as ei:
        await me_router.delete_me(
            payload, Response(), user=user, db=session, settings=get_settings()
        )
    assert ei.value.status_code == 401


@pytest.mark.asyncio
async def test_delete_me_route_succeeds_with_correct_password(session, make_user, mailbox):
    user = await make_user(email="dm-ok-rt@example.com", password="hunter2hunter2")
    payload = AccountDeleteRequest(password="hunter2hunter2")
    out = await me_router.delete_me(
        payload, Response(), user=user, db=session, mailer=app.state.mailer, settings=get_settings()
    )
    assert out.purge_after > datetime.now(UTC)
    assert [m.to for m in mailbox.sent] == ["dm-ok-rt@example.com"]


@pytest.mark.asyncio
async def test_me_route_returns_authed_user(session, make_user):
    user = await make_user(email="me-rt@example.com")
    settings = get_settings()
    request = _request(cookies={"csrf_token": "ignored-here"})
    out = await me_router.me(request, user=user, db=session, settings=settings)
    assert out.email == "me-rt@example.com"


# ---------------------------------------------------------------------------
# The subscription on /me (NEU-3411)
# ---------------------------------------------------------------------------


async def test_a_comped_account_has_no_subscription(entitled_client):
    r = await entitled_client.get("/me")

    assert r.json()["entitled"] is True
    assert r.json()["subscription"] is None
    # The one date a comp has, for the settings page to show (SB-14).
    assert datetime.fromisoformat(r.json()["entitled_until"]) == ENTITLED_UNTIL


async def test_an_account_that_never_had_access_has_no_access_date(authed_client):
    r = await authed_client.get("/me")

    assert r.json()["entitled"] is False
    assert r.json()["entitled_until"] is None


@pytest.mark.parametrize(
    ("status", "grace_until"),
    [("trialing", None), ("past_due", "2099-01-08T00:00:00Z"), ("canceled", None)],
)
async def test_a_subscription_is_on_me_whatever_its_status(
    authed_client, session, make_subscription, status, grace_until
):
    subscription = await make_subscription(
        authed_client.user, paid_until=datetime(2099, 1, 8, tzinfo=UTC), status=status
    )
    subscription.trial_end = datetime(2099, 1, 1, tzinfo=UTC)
    subscription.cancel_at_period_end = True
    await session.commit()

    r = await authed_client.get("/me")

    assert r.json()["subscription"] == {
        "status": status,
        "plan": "monthly",
        "current_period_end": "2099-01-01T00:00:00Z",
        "cancel_at_period_end": True,
        "trial_end": "2099-01-01T00:00:00Z",
        "grace_until": grace_until,
    }


async def test_sign_in_and_a_rename_carry_the_subscription_too(
    authed_client, session, make_subscription
):
    """The frontend writes either answer over the one `GET /me` gave it."""
    await make_subscription(authed_client.user, paid_until=datetime(2099, 1, 1, tzinfo=UTC))
    password = "hunter2hunter2"

    answers = [
        await authed_client.patch(
            "/me", json={"display_name": "Renamed", "current_password": password}
        ),
        await authed_client.post(
            "/auth/login", json={"email": "user@example.com", "password": password}
        ),
    ]

    assert [(r.status_code, r.json()["subscription"]["status"]) for r in answers] == [
        (200, "active")
    ] * 2


# ---------------------------------------------------------------------------
# PATCH /me — change the display name (NEU-2597, AM-4)
# ---------------------------------------------------------------------------


async def _display_name(session, user_id) -> str:
    return (
        await session.execute(
            select(User.display_name)
            .where(User.id == user_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def test_patch_me_changes_the_name_and_answers_the_account(authed_client, session):
    user_id = authed_client.user.id  # type: ignore[attr-defined]
    csrf = authed_client.headers["X-CSRF-Token"]
    r = await authed_client.patch(
        "/me", json={"display_name": "New Name", "current_password": "hunter2hunter2"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["display_name"] == "New Name"
    assert body["email"] == "user@example.com"
    assert body["csrf_token"] == csrf
    # Not rotated: no new session or CSRF cookie is set.
    assert "set-cookie" not in r.headers
    assert await _display_name(session, user_id) == "New Name"


async def test_patch_me_works_for_an_unentitled_account(authed_client):
    """`authed_client` holds no grant (AM-3): the route is not subscriber functionality."""
    r = await authed_client.get("/me")
    assert r.json()["entitled"] is False
    r = await authed_client.patch(
        "/me", json={"display_name": "Renamed", "current_password": "hunter2hunter2"}
    )
    assert r.status_code == 200


async def test_patch_me_with_the_current_name_is_a_200(authed_client):
    r = await authed_client.patch(
        "/me", json={"display_name": "Test User", "current_password": "hunter2hunter2"}
    )
    assert r.status_code == 200
    assert r.json()["display_name"] == "Test User"


async def test_patch_me_with_a_wrong_password_is_401_and_changes_nothing(authed_client, session):
    user_id = authed_client.user.id  # type: ignore[attr-defined]
    r = await authed_client.patch("/me", json={"display_name": "Nope", "current_password": "wrong"})
    assert r.status_code == 401
    assert r.json()["detail"] == "invalid_credentials"
    assert await _display_name(session, user_id) == "Test User"


@pytest.mark.parametrize("bad", ["", "x" * 101, "two\nlines"])
async def test_patch_me_refuses_an_invalid_name(authed_client, session, bad):
    user_id = authed_client.user.id  # type: ignore[attr-defined]
    r = await authed_client.patch(
        "/me", json={"display_name": bad, "current_password": "hunter2hunter2"}
    )
    assert r.status_code == 422
    assert await _display_name(session, user_id) == "Test User"


async def test_patch_me_requires_csrf(session, make_user):
    from upmovies.app import tokens
    from upmovies.app.repos import session_repo

    user = await make_user(email="rename-nocsrf@example.com")
    sess_id = tokens.new_session_id()
    await session_repo.create(
        session, session_id=sess_id, user_id=user.id, ttl_days=30, user_agent=None, ip=None
    )
    await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        c.cookies.set("upmovies_session", sess_id, domain="test")
        r = await c.patch(
            "/me", json={"display_name": "New Name", "current_password": "hunter2hunter2"}
        )
    assert r.status_code == 403
    assert await _display_name(session, user.id) == "Test User"


# --- POST /me/onboarding/complete (IO-7, IO-8, NEU-2618) ---------------------------------------


async def _onboarded_at(session, user_id) -> datetime | None:
    return await session.scalar(
        select(User.onboarded_at)
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
    )


async def test_me_says_a_fresh_account_is_not_onboarded(authed_client):
    r = await authed_client.get("/me")
    assert r.status_code == 200
    assert r.json()["onboarded"] is False


async def test_completing_onboarding_marks_the_account_once(entitled_client, session):
    user_id = entitled_client.user.id  # type: ignore[attr-defined]

    r = await entitled_client.post("/me/onboarding/complete")

    assert r.status_code == 200
    body = r.json()
    assert body["onboarded"] is True
    assert body["id"] == str(user_id)
    # The token the caller already holds, so the reply can replace the `["me"]` query.
    assert body["csrf_token"] == entitled_client.headers["X-CSRF-Token"]
    first = await _onboarded_at(session, user_id)
    assert first is not None
    assert (await entitled_client.get("/me")).json()["onboarded"] is True

    again = await entitled_client.post("/me/onboarding/complete")

    assert again.status_code == 200
    assert again.json()["onboarded"] is True
    assert await _onboarded_at(session, user_id) == first


async def test_completing_onboarding_is_403_without_a_grant(authed_client, session):
    r = await authed_client.post("/me/onboarding/complete")

    assert r.status_code == 403
    assert r.json()["detail"] == "entitlement_required"
    assert await _onboarded_at(session, authed_client.user.id) is None  # type: ignore[attr-defined]


async def test_completing_onboarding_requires_csrf(entitled_client, session):
    # A live session and the CSRF cookie, but no header: the double submit fails.
    del entitled_client.headers["X-CSRF-Token"]

    r = await entitled_client.post("/me/onboarding/complete")

    assert r.status_code == 403
    assert r.json()["detail"] == "csrf_invalid"
    assert await _onboarded_at(session, entitled_client.user.id) is None  # type: ignore[attr-defined]


async def test_completing_onboarding_requires_a_session(client):
    r = await client.post("/me/onboarding/complete")
    assert r.status_code == 401


async def test_marking_an_already_marked_account_keeps_the_first_date(session, make_user):
    """The second of two racing requests: both saw NULL in process, and the condition in the
    UPDATE is what keeps the first date (IO-8)."""
    from upmovies.app.repos import user_repo

    user = await make_user(email="onboard-race@example.com")
    first = datetime(2026, 1, 1, tzinfo=UTC)
    await user_repo.mark_onboarded(session, user.id, first)
    await user_repo.mark_onboarded(session, user.id, datetime(2026, 6, 1, tzinfo=UTC))
    await session.commit()

    assert await _onboarded_at(session, user.id) == first
