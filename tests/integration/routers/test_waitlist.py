"""`POST /waitlist` (NEU-2627, WL-9): a visitor joins the waitlist.

Public: the `client` fixture here carries no session and no CSRF header, which is all a visitor
without an account has."""

from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from upmovies.app.models import WaitlistEntry
from upmovies.app.rate_limit import MemoryStore, get_rate_limit_store
from upmovies.app.turnstile import TurnstileUnavailable
from upmovies.config import get_settings
from upmovies.main import app


@pytest.fixture
async def client(session):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        yield c


# A signup the challenge decides, to hold the join's refusals to signup's own.
_SIGNUP = {
    "email": "bot@example.com",
    "password": "hunter2hunter2",
    "display_name": "Bot",
    "turnstile_token": "solved",
}


def _body(email: str = "visitor@example.com") -> dict[str, str]:
    return {"email": email, "turnstile_token": "solved"}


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


def _answer(r: httpx.Response) -> tuple[int, bytes, list[tuple[str, str]]]:
    """Everything a caller can read from a response, but the clock."""
    headers = sorted((k, v) for k, v in r.headers.items() if k.lower() != "date")
    return r.status_code, r.content, headers


async def test_a_new_address_gets_one_bare_entry(client, session):
    r = await client.post("/waitlist", json=_body())

    assert r.status_code == 204
    [entry] = await _entries(session)
    assert entry.email == "visitor@example.com"
    assert entry.user_id is None
    assert entry.remove_token
    assert entry.created_at is not None


async def test_joining_twice_leaves_one_entry(client, session):
    """Case-insensitively: the column is CITEXT, like `app.user.email`."""
    await client.post("/waitlist", json=_body("twice@example.com"))
    [first] = await _entries(session)

    r = await client.post("/waitlist", json=_body("TWICE@example.com"))

    assert r.status_code == 204
    [entry] = await _entries(session)
    assert entry.id == first.id
    assert entry.remove_token == first.remove_token


async def test_an_address_an_account_holds_joins_as_that_account(client, session, make_user):
    """WL-8: an address held by an account never has a bare entry."""
    user = await make_user(email="Member@example.com")

    r = await client.post("/waitlist", json=_body("member@example.com"))
    again = await client.post("/waitlist", json=_body("member@example.com"))

    assert (r.status_code, again.status_code) == (204, 204)
    [entry] = await _entries(session)
    assert entry.user_id == user.id
    assert entry.email is None


async def test_the_three_outcomes_answer_identically(client, make_user):
    """New, already listed, held by an account: a caller cannot tell which (WL-9)."""
    await make_user(email="member@example.com")

    new = await client.post("/waitlist", json=_body("fresh@example.com"))
    listed = await client.post("/waitlist", json=_body("fresh@example.com"))
    held = await client.post("/waitlist", json=_body("member@example.com"))

    assert _answer(new) == _answer(listed) == _answer(held)
    assert new.content == b""


async def test_a_closed_waitlist_refuses_before_the_challenge_is_spent(client, session, turnstile):
    with _settings_override(waitlist_open=False):
        r = await client.post("/waitlist", json=_body())

    assert r.status_code == 403
    assert r.json() == {"detail": "waitlist_closed"}
    assert turnstile.seen == []
    assert await _entries(session) == []


async def test_a_failed_challenge_is_refused_as_signup_refuses_it(client, session, turnstile):
    turnstile.verdict = False

    r = await client.post("/waitlist", json=_body())
    signup = await client.post("/auth/signup", json=_SIGNUP)

    assert r.status_code == signup.status_code == 403
    assert r.json() == signup.json() == {"detail": "invalid_turnstile"}
    assert turnstile.seen[0] == "solved"
    assert await _entries(session) == []


async def test_an_unreachable_turnstile_is_a_503_as_for_signup(client, session, turnstile):
    turnstile.failure = TurnstileUnavailable("siteverify is down")

    r = await client.post("/waitlist", json=_body())
    signup = await client.post("/auth/signup", json=_SIGNUP)

    assert r.status_code == signup.status_code == 503
    assert r.json() == signup.json() == {"detail": "turnstile_unavailable"}
    assert await _entries(session) == []


async def test_a_bad_address_is_refused_before_anything_else(client, session, turnstile):
    r = await client.post("/waitlist", json=_body("not-an-address"))

    assert r.status_code == 422
    assert turnstile.seen == []
    assert await _entries(session) == []


async def test_joining_sends_no_mail(client, make_user, mailbox):
    """WL-5: not to a new address, and not to an account's either."""
    await make_user(email="member@example.com")

    await client.post("/waitlist", json=_body("fresh@example.com"))
    await client.post("/waitlist", json=_body("member@example.com"))

    assert mailbox.sent == []


async def test_a_purged_account_takes_its_entry_with_it(client, session, make_user):
    """`user_id` cascades, so the purge (AM-22) needs no step of its own."""
    user = await make_user(email="member@example.com")
    await client.post("/waitlist", json=_body("member@example.com"))

    await session.delete(user)
    await session.commit()

    assert await _entries(session) == []


async def test_the_join_draws_on_the_waitlist_bucket(client):
    """The suite runs with the limiter off; this turns it on with a two-request bucket."""
    settings = get_settings().model_copy(
        update={"rate_limit_enabled": True, "rate_limit_waitlist": "2/1"}
    )
    store = MemoryStore(clock=lambda: 1000.0)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_rate_limit_store] = lambda: store
    try:
        answers = [
            await client.post("/waitlist", json=_body(f"burst{i}@example.com")) for i in range(3)
        ]
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_rate_limit_store, None)

    assert [r.status_code for r in answers] == [204, 204, 429]
    assert answers[2].json()["bucket"] == "waitlist"
