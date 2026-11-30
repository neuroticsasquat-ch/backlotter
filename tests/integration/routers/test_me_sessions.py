"""Integration tests for `/me/sessions` (AM-5 to AM-7, NEU-2595)."""

import uuid
from datetime import UTC, datetime, timedelta

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from upmovies.app import tokens
from upmovies.app.models import Session
from upmovies.app.repos import session_repo
from upmovies.main import app

CHROME = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/131.0 Safari/537.36"


async def _open_session(
    db,
    user_id,
    *,
    ttl_days: int = 30,
    user_agent: str | None = None,
    ip: str | None = None,
    last_seen_at: datetime | None = None,
) -> Session:
    """A session row for `user_id`, as sign-in would leave it. A negative `ttl_days` makes an
    expired one."""
    sess_id = tokens.new_session_id()
    await session_repo.create(
        db, session_id=sess_id, user_id=user_id, ttl_days=ttl_days, user_agent=user_agent, ip=ip
    )
    await db.commit()
    if last_seen_at is not None:
        await db.execute(
            update(Session).where(Session.id == sess_id).values(last_seen_at=last_seen_at)
        )
        await db.commit()
    return (
        await db.execute(
            select(Session).where(Session.id == sess_id).execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _own_session(db, client) -> Session:
    """The session `authed_client` signs its requests with: the fixture opens exactly one."""
    return (await db.execute(select(Session).where(Session.user_id == client.user.id))).scalar_one()


def _cookie_client(sess_id: str, *, csrf_cookie: str | None = None) -> AsyncClient:
    """A browser holding only this session cookie: no CSRF cookie or header. The cookie goes as
    a header, as `authed_client`'s does: httpx's jar files a cookie set for the dotless host
    `test` under `test.local` and never sends it."""
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={
            "cookie": f"upmovies_session={sess_id}"
            + (f"; csrf_token={csrf_cookie}" if csrf_cookie else "")
        },
    )


async def _me_status(sess_id: str) -> int:
    """`GET /me` as a browser holding only this session cookie."""
    async with _cookie_client(sess_id) as c:
        r = await c.get("/me")
    return r.status_code


async def test_list_answers_live_sessions_with_the_callers_first(authed_client, session, make_user):
    user_id = authed_client.user.id
    own = await _own_session(session, authed_client)
    other = await _open_session(session, user_id, user_agent=CHROME, ip="203.0.113.7")
    expired = await _open_session(session, user_id, ttl_days=-1)
    stranger = await make_user(email="stranger@example.com")
    strangers = await _open_session(session, stranger.id)

    r = await authed_client.get("/me/sessions")

    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["id"] for i in items] == [str(own.public_id), str(other.public_id)]
    assert [i["current"] for i in items] == [True, False]
    assert items[1]["user_agent"] == CHROME
    assert items[1]["ip"] == "203.0.113.7"
    assert items[0]["user_agent"] is None and items[0]["ip"] is None
    assert set(items[0]) == {"id", "user_agent", "ip", "created_at", "last_seen_at", "current"}
    # AM-5: the cookie value is the primary key, and no response carries any.
    for sess in (own, other, expired, strangers):
        assert sess.id not in r.text


async def test_list_puts_the_callers_session_first_whatever_its_last_seen(authed_client, session):
    user_id = authed_client.user.id
    own = await _own_session(session, authed_client)
    now = datetime.now(UTC)
    older = await _open_session(session, user_id, last_seen_at=now - timedelta(days=2))
    # Seen "later" than the caller's own, which is touched to now by this very request.
    newest = await _open_session(session, user_id, last_seen_at=now + timedelta(hours=1))
    newer = await _open_session(session, user_id, last_seen_at=now - timedelta(hours=1))

    r = await authed_client.get("/me/sessions")

    assert [i["id"] for i in r.json()["items"]] == [
        str(own.public_id),
        str(newest.public_id),
        str(newer.public_id),
        str(older.public_id),
    ]


async def test_list_is_open_to_an_unentitled_account(authed_client):
    # `authed_client` holds no grant (D-37), and AM-3 opens the page to every account.
    assert authed_client.user.entitled_until is None
    r = await authed_client.get("/me/sessions")
    assert r.status_code == 200


async def test_list_requires_a_session():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        r = await c.get("/me/sessions")
    assert r.status_code == 401


async def test_ending_another_session_signs_it_out(authed_client, session):
    other = await _open_session(session, authed_client.user.id)
    assert await _me_status(other.id) == 200

    r = await authed_client.delete(f"/me/sessions/{other.public_id}")

    assert r.status_code == 204
    assert r.content == b""
    assert await _me_status(other.id) == 401
    assert (await authed_client.get("/me")).status_code == 200


async def test_ending_a_session_the_caller_cannot_see_is_404(authed_client, session, make_user):
    expired = await _open_session(session, authed_client.user.id, ttl_days=-1)
    stranger = await make_user(email="stranger@example.com")
    strangers = await _open_session(session, stranger.id)

    for public_id in (uuid.uuid4(), "not-a-uuid", expired.public_id, strangers.public_id):
        r = await authed_client.delete(f"/me/sessions/{public_id}")
        assert r.status_code == 404
        assert r.json()["detail"] == "session_not_found"
        assert expired.id not in r.text and strangers.id not in r.text

    # And nothing was deleted on the way.
    assert await _me_status(strangers.id) == 200


async def test_ending_the_callers_own_session_is_409(authed_client, session):
    own = await _own_session(session, authed_client)

    r = await authed_client.delete(f"/me/sessions/{own.public_id}")

    assert r.status_code == 409
    assert r.json()["detail"] == "current_session"
    assert own.id not in r.text
    assert (await authed_client.get("/me")).status_code == 200


async def test_ending_the_others_keeps_only_the_callers(authed_client, session, make_user):
    user_id = authed_client.user.id
    others = [await _open_session(session, user_id) for _ in range(2)]
    stranger = await make_user(email="stranger@example.com")
    strangers = await _open_session(session, stranger.id)

    r = await authed_client.delete("/me/sessions")

    assert r.status_code == 204
    assert r.content == b""
    assert (await authed_client.get("/me")).status_code == 200
    for sess in others:
        assert await _me_status(sess.id) == 401
    assert await _me_status(strangers.id) == 200
    items = (await authed_client.get("/me/sessions")).json()["items"]
    assert [i["current"] for i in items] == [True]


async def test_both_deletes_require_csrf(authed_client, session):
    own = await _own_session(session, authed_client)
    other = await _open_session(session, authed_client.user.id)

    # A live session, so the refusal is the CSRF check's and not auth's: the router resolves the
    # user before `require_csrf` runs. Once with no CSRF cookie at all, once with the cookie but
    # no header.
    for csrf_cookie in (None, tokens.new_csrf_token()):
        async with _cookie_client(own.id, csrf_cookie=csrf_cookie) as c:
            one = await c.delete(f"/me/sessions/{other.public_id}")
            rest = await c.delete("/me/sessions")
        for r in (one, rest):
            assert r.status_code == 403
            assert r.json()["detail"] == "csrf_invalid"

    assert await _me_status(other.id) == 200
