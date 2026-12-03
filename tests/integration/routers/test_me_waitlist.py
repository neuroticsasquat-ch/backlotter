"""`/me/waitlist` (NEU-2632, WL-12): an account joins the waitlist as itself, sees when it
joined, and leaves.

`authed_client`'s account is unverified and holds no grant, so every test here is also one of
WL-6's: neither is asked."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from upmovies.app.models import Session, WaitlistEntry
from upmovies.config import get_settings
from upmovies.main import app


@pytest.fixture
async def client(session):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        yield c


@contextmanager
def _settings_override(**overrides: object) -> Iterator[None]:
    app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(update=overrides)
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_settings, None)


async def _entries(session) -> list[WaitlistEntry]:
    rows = await session.execute(select(WaitlistEntry).execution_options(populate_existing=True))
    return list(rows.scalars())


async def test_joining_answers_the_date_and_get_reads_it_back(authed_client, session):
    before = await authed_client.get("/me/waitlist")

    joined = await authed_client.put("/me/waitlist")
    after = await authed_client.get("/me/waitlist")

    assert before.status_code == 200
    assert before.json() == {"joined_at": None}
    assert joined.status_code == 200
    assert joined.json()["joined_at"] is not None
    assert after.json() == joined.json()
    [entry] = await _entries(session)
    assert entry.user_id == authed_client.user.id
    assert entry.email is None
    assert datetime.fromisoformat(joined.json()["joined_at"]) == entry.created_at


async def test_joining_twice_keeps_the_first_date_and_one_entry(authed_client, session):
    first = await authed_client.put("/me/waitlist")
    second = await authed_client.put("/me/waitlist")

    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(await _entries(session)) == 1


async def test_leaving_answers_204_twice_running(authed_client, session):
    await authed_client.put("/me/waitlist")

    first = await authed_client.delete("/me/waitlist")
    second = await authed_client.delete("/me/waitlist")

    assert (first.status_code, second.status_code) == (204, 204)
    assert first.content == b""
    assert await _entries(session) == []
    assert (await authed_client.get("/me/waitlist")).json() == {"joined_at": None}


async def test_leaving_takes_only_the_accounts_own_entry(authed_client, session, make_user):
    other = await make_user(email="other@example.com")
    session.add(WaitlistEntry(user_id=other.id, remove_token="other-token"))
    session.add(WaitlistEntry(email="visitor@example.com", remove_token="visitor-token"))
    await session.commit()
    await authed_client.put("/me/waitlist")

    await authed_client.delete("/me/waitlist")

    assert {(e.user_id, e.email) for e in await _entries(session)} == {
        (other.id, None),
        (None, "visitor@example.com"),
    }


async def test_a_closed_waitlist_refuses_a_join_but_not_a_leave(authed_client, session):
    await authed_client.put("/me/waitlist")

    with _settings_override(waitlist_open=False):
        # Already joined: the refusal is about the switch, not about what the account holds.
        join = await authed_client.put("/me/waitlist")
        leave = await authed_client.delete("/me/waitlist")
        rejoin = await authed_client.put("/me/waitlist")

    assert join.status_code == 403
    assert join.json() == {"detail": "waitlist_closed"}
    assert leave.status_code == 204
    assert rejoin.status_code == 403
    assert await _entries(session) == []


async def test_an_unverified_unentitled_account_can_join(authed_client):
    """WL-6, and WL-12's "never on entitlement"."""
    assert authed_client.user.email_verified_at is None
    assert authed_client.user.entitled_until is None

    assert (await authed_client.put("/me/waitlist")).status_code == 200


async def test_an_entitled_account_can_join_too(entitled_client):
    """The server does not check entitlement either way (WL-12)."""
    assert (await entitled_client.put("/me/waitlist")).status_code == 200


async def test_the_writes_need_the_csrf_header(authed_client, session):
    """The session and CSRF cookies `authed_client` holds, without the header that echoes the
    token: what a cross-site request would send."""
    own = (
        await session.execute(select(Session).where(Session.user_id == authed_client.user.id))
    ).scalar_one()
    csrf = authed_client.headers["X-CSRF-Token"]
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"cookie": f"upmovies_session={own.id}; csrf_token={csrf}"},
    ) as c:
        put = await c.put("/me/waitlist")
        delete = await c.delete("/me/waitlist")
        read = await c.get("/me/waitlist")

    assert (put.status_code, delete.status_code) == (403, 403)
    assert read.status_code == 200
    assert await _entries(session) == []


async def test_every_route_needs_a_session(client):
    answers = [
        await client.get("/me/waitlist"),
        await client.put("/me/waitlist"),
        await client.delete("/me/waitlist"),
    ]

    assert [r.status_code for r in answers] == [401, 401, 401]


async def test_a_join_never_answers_the_remove_token(authed_client, session):
    r = await authed_client.put("/me/waitlist")

    [entry] = await _entries(session)
    assert entry.remove_token not in r.text
    assert set(r.json()) == {"joined_at"}
    assert datetime.fromisoformat(r.json()["joined_at"]).tzinfo is not None
    assert datetime.fromisoformat(r.json()["joined_at"]) <= datetime.now(UTC)
