"""Pending deletion end to end (NEU-2596, AM-13 to AM-17, AM-24, ADR-0030): `DELETE /me` puts
the account pending and removes nothing, sign-in refuses it with the date, and
`POST /auth/restore` takes it back out.

The notice mail (NEU-2599, AM-19) is asserted here too, against the autouse `mailbox`
(`tests/fixtures/mail.py`), so the template really renders. The purge and the delivery gates
are other tickets; nothing here removes an account."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from tests.fixtures.users import _build_authed_client
from upmovies.app.deletion import is_pending_deletion, not_pending_deletion_clause
from upmovies.app.errors import InvalidToken
from upmovies.app.models import Follow, LoginAttempt, Session, User, UserSettings
from upmovies.app.services import (
    account_service,
    deletion_service,
    email_change_service,
    reset_service,
    settings_service,
)
from upmovies.config import get_settings
from upmovies.mail import Envelope, MailGateway, MessageId
from upmovies.main import app

PASSWORD = "hunter2hunter2"
COOKIES = ("upmovies_session", "csrf_token")


@pytest.fixture
async def client(session):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        yield c


def _set_cookies(response) -> list[str]:
    return [v for k, v in response.headers.multi_items() if k.lower() == "set-cookie"]


async def _reread(session, user: User) -> User:
    return (
        await session.execute(
            select(User).where(User.id == user.id), execution_options={"populate_existing": True}
        )
    ).scalar_one()


async def _make_pending(session, make_user, *, email: str) -> User:
    user = await make_user(email=email, password=PASSWORD)
    user.purge_after = datetime.now(UTC) + timedelta(days=14)
    await session.commit()
    return user


async def _attempts(session, email: str) -> int:
    return (
        await session.execute(
            select(func.count()).select_from(LoginAttempt).where(LoginAttempt.email == email)
        )
    ).scalar_one()


# ---------------------------------------------------------------------------
# DELETE /me — the request (AM-14)
# ---------------------------------------------------------------------------


async def test_a_deletion_request_puts_the_account_pending_and_removes_nothing(
    authed_client, session
):
    user = authed_client.user  # type: ignore[attr-defined]
    session.add(Follow(user_id=user.id, entity_type="person", entity_id="287", source="manual"))
    await settings_service.get_or_create(session, user=user)
    await session.commit()

    before = datetime.now(UTC)
    r = await authed_client.request("DELETE", "/me", json={"password": PASSWORD})

    assert r.status_code == 200
    purge_after = datetime.fromisoformat(r.json()["purge_after"])
    expected = before + timedelta(days=get_settings().account_deletion_grace_days)
    assert abs(purge_after - expected) < timedelta(minutes=1)

    stored = await _reread(session, user)
    assert stored.purge_after == purge_after
    assert is_pending_deletion(stored)
    follows = select(func.count()).select_from(Follow).where(Follow.user_id == user.id)
    assert (await session.execute(follows)).scalar_one() == 1
    found = select(UserSettings).where(UserSettings.user_id == user.id)
    assert (await session.execute(found)).scalar_one_or_none() is not None
    sessions = select(func.count()).select_from(Session).where(Session.user_id == user.id)
    assert (await session.execute(sessions)).scalar_one() == 0

    cleared = _set_cookies(r)
    for name in COOKIES:
        assert any(h.startswith(f"{name}=") and "Max-Age=0" in h for h in cleared), name


async def test_a_deletion_request_retires_a_pending_email_change_but_not_a_reset(
    authed_client, session
):
    user = authed_client.user  # type: ignore[attr-defined]
    settings = get_settings()
    change_token = await email_change_service.issue(
        session, user=user, new_email="moved@example.com", settings=settings
    )
    reset_token = await reset_service.issue(session, user=user, settings=settings)

    r = await authed_client.request("DELETE", "/me", json={"password": PASSWORD})
    assert r.status_code == 200

    with pytest.raises(InvalidToken):
        await email_change_service.confirm(session, token=change_token)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        reset = await c.post(
            "/auth/reset", json={"token": reset_token, "new_password": "a-new-password"}
        )
    assert reset.status_code == 204
    # A reset restores nothing (AM-17): the owner still has to sign in and say yes.
    assert is_pending_deletion(await _reread(session, user))


async def test_a_deletion_request_with_the_wrong_password_changes_nothing(authed_client, session):
    user = authed_client.user  # type: ignore[attr-defined]
    r = await authed_client.request("DELETE", "/me", json={"password": "wrong"})

    assert r.status_code == 401
    assert r.json()["detail"] == "invalid_credentials"
    assert not is_pending_deletion(await _reread(session, user))
    assert (await authed_client.get("/me")).status_code == 200


async def test_an_admin_may_request_deletion_of_their_own_account(admin_authed_client, session):
    """AM-24: no last-admin guard. `ADMIN_TOKEN` is unaffected, and there are 14 days."""
    r = await admin_authed_client.request("DELETE", "/me", json={"password": PASSWORD})
    assert r.status_code == 200
    assert is_pending_deletion(await _reread(session, admin_authed_client.user))  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# The notice mail (AM-19)
# ---------------------------------------------------------------------------


class _FailingTransport:
    """A provider having a bad minute: the httpx failure the Resend adapter would raise."""

    async def send(self, envelope: Envelope) -> MessageId:
        raise httpx.ConnectError("the mail provider is unreachable")

    async def aclose(self) -> None:
        pass


async def test_a_deletion_request_mails_the_account_once_with_the_date_and_the_way_back(
    authed_client, mailbox
):
    user = authed_client.user  # type: ignore[attr-defined]
    assert user.email_verified_at is None  # the notice goes to an unverified address too

    r = await authed_client.request("DELETE", "/me", json={"password": PASSWORD})

    assert r.status_code == 200
    assert len(mailbox.sent) == 1
    sent = mailbox.sent[0]
    assert sent.to == user.email
    assert sent.subject == "Your Backlotter account is scheduled for deletion"
    purge_after = datetime.fromisoformat(r.json()["purge_after"])
    date_label = deletion_service.purge_date_label(purge_after)
    login_url = account_service.login_url(get_settings())
    for part in (sent.text, sent.html):
        assert date_label in part
        assert login_url in part


async def test_a_deletion_request_with_the_wrong_password_sends_nothing(authed_client, mailbox):
    r = await authed_client.request("DELETE", "/me", json={"password": "wrong"})

    assert r.status_code == 401
    assert mailbox.sent == []


async def test_a_failing_provider_does_not_fail_the_deletion_request(authed_client, session):
    """The account is already pending when the send fails, so the request says so."""
    app.state.mailer = MailGateway(get_settings(), transport=_FailingTransport())
    user = authed_client.user  # type: ignore[attr-defined]

    r = await authed_client.request("DELETE", "/me", json={"password": PASSWORD})

    assert r.status_code == 200
    assert is_pending_deletion(await _reread(session, user))


# ---------------------------------------------------------------------------
# POST /auth/login — a pending account cannot sign in (AM-15)
# ---------------------------------------------------------------------------


async def test_signing_in_to_a_pending_account_is_a_409_with_the_date_and_no_session(
    client, session, make_user
):
    user = await _make_pending(session, make_user, email="pending@example.com")
    await client.post("/auth/login", json={"email": user.email, "password": "wrong"})

    r = await client.post("/auth/login", json={"email": user.email, "password": PASSWORD})

    assert r.status_code == 409
    body = r.json()
    assert body["detail"] == "account_pending_deletion"
    assert datetime.fromisoformat(body["purge_after"]) == user.purge_after
    assert _set_cookies(r) == []
    sessions = select(func.count()).select_from(Session).where(Session.user_id == user.id)
    assert (await session.execute(sessions)).scalar_one() == 0
    # The password was right, so the address's failed attempts are cleared as for any sign-in.
    assert await _attempts(session, user.email) == 0


async def test_a_wrong_password_on_a_pending_account_answers_as_for_any_account(
    client, session, make_user
):
    pending = await _make_pending(session, make_user, email="pending@example.com")
    await make_user(email="ordinary@example.com", password=PASSWORD)

    r_pending = await client.post("/auth/login", json={"email": pending.email, "password": "x"})
    r_ordinary = await client.post(
        "/auth/login", json={"email": "ordinary@example.com", "password": "x"}
    )

    assert r_pending.status_code == r_ordinary.status_code == 401
    assert r_pending.content == r_ordinary.content
    assert _set_cookies(r_pending) == _set_cookies(r_ordinary) == []
    assert await _attempts(session, pending.email) == 1


async def test_a_locked_out_pending_account_answers_401_even_with_the_right_password(
    client, session, make_user
):
    pending = await _make_pending(session, make_user, email="pending@example.com")
    for _ in range(get_settings().login_lockout_threshold):
        await client.post("/auth/login", json={"email": pending.email, "password": "x"})

    r = await client.post("/auth/login", json={"email": pending.email, "password": PASSWORD})

    assert r.status_code == 401
    assert r.json() == {"detail": "invalid_credentials"}


async def test_a_session_on_a_pending_account_is_refused(authed_client, session):
    """The belt (AM-15): a session row that survived the request still resolves to nobody."""
    user = authed_client.user  # type: ignore[attr-defined]
    user.purge_after = datetime.now(UTC) + timedelta(days=14)
    await session.commit()

    r = await authed_client.get("/me")
    assert r.status_code == 401
    assert r.json()["detail"] == "auth_required"


# ---------------------------------------------------------------------------
# POST /auth/restore (AM-16)
# ---------------------------------------------------------------------------


async def test_restoring_a_pending_account_signs_in_and_clears_the_date(client, session, make_user):
    user = await _make_pending(session, make_user, email="pending@example.com")

    r = await client.post("/auth/restore", json={"email": user.email, "password": PASSWORD})

    assert r.status_code == 200
    body = r.json()
    assert body["email"] == user.email
    assert body["csrf_token"]
    assert {c.name for c in r.cookies.jar} >= set(COOKIES)
    assert not is_pending_deletion(await _reread(session, user))
    assert (await client.get("/me")).status_code == 200


async def test_restoring_an_account_that_is_not_pending_answers_as_login_does(
    client, session, make_user
):
    user = await make_user(email="ordinary@example.com", password=PASSWORD)
    creds = {"email": user.email, "password": PASSWORD}

    r_login = await client.post("/auth/login", json=creds)
    r_restore = await client.post("/auth/restore", json=creds)

    assert r_login.status_code == r_restore.status_code == 200
    # The same account, minus the CSRF token, which is fresh per sign-in.
    login_body = {k: v for k, v in r_login.json().items() if k != "csrf_token"}
    restore_body = {k: v for k, v in r_restore.json().items() if k != "csrf_token"}
    assert restore_body == login_body
    assert {c.name for c in r_restore.cookies.jar} >= set(COOKIES)
    assert not is_pending_deletion(await _reread(session, user))


async def test_restore_with_the_wrong_password_is_a_401_that_counts_toward_the_lockout(
    client, session, make_user
):
    pending = await _make_pending(session, make_user, email="pending@example.com")
    ordinary = await make_user(email="ordinary@example.com", password=PASSWORD)

    for user in (pending, ordinary):
        r = await client.post("/auth/restore", json={"email": user.email, "password": "x"})
        assert r.status_code == 401
        assert r.json() == {"detail": "invalid_credentials"}
        assert _set_cookies(r) == []
        assert await _attempts(session, user.email) == 1
    assert is_pending_deletion(await _reread(session, pending))


async def test_restore_needs_no_csrf_token(client, session, make_user):
    """Unauthenticated, like login: there is no session for a cross-site post to borrow."""
    user = await _make_pending(session, make_user, email="pending@example.com")
    r = await client.post("/auth/restore", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# The full round trip, and the batch clause
# ---------------------------------------------------------------------------


async def test_request_then_refuse_then_restore(session, make_user):
    user = await make_user(email="roundtrip@example.com", password=PASSWORD)
    async with await _build_authed_client(session, user) as authed:
        assert (await authed.request("DELETE", "/me", json={"password": PASSWORD})).is_success

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        creds = {"email": user.email, "password": PASSWORD}
        assert (await c.post("/auth/login", json=creds)).status_code == 409
        assert (await c.post("/auth/restore", json=creds)).status_code == 200
        c.cookies.clear()
        assert (await c.post("/auth/login", json=creds)).status_code == 200


async def test_the_clause_keeps_only_accounts_that_are_not_pending(session, make_user):
    await _make_pending(session, make_user, email="pending@example.com")
    ordinary = await make_user(email="ordinary@example.com", password=PASSWORD)

    rows = (await session.execute(select(User.id).where(not_pending_deletion_clause()))).all()
    assert [r.id for r in rows] == [ordinary.id]
