"""Integration tests for `POST /me/export` (AM-10 to AM-12, NEU-2603)."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update

from tests.fixtures.catalog import add_film
from upmovies.app import tokens
from upmovies.app.models import (
    Follow,
    Invite,
    LoginAttempt,
    Notification,
    Session,
    User,
    UserSettings,
    WaitlistEntry,
)
from upmovies.app.rate_limit import MemoryStore, get_rate_limit_store
from upmovies.app.repos import (
    email_token_repo,
    follow_repo,
    import_candidate_repo,
    import_job_repo,
    session_repo,
    tmdb_auth_repo,
    user_settings_repo,
)
from upmovies.config import get_settings
from upmovies.main import app
from upmovies.news.models import Event

PASSWORD = "hunter2hunter2"  # `make_user`'s default, which `authed_client` signs up with
BODY = {"current_password": PASSWORD}
ONBOARDED_AT = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)

SECTIONS = {
    "schema_version",
    "exported_at",
    "account",
    "settings",
    "follows",
    "imports",
    "notifications",
    "sessions",
    "sign_in_attempts",
    "email_requests",
    "invites",
    "waitlist",
    "subscription",
}


@pytest.fixture
async def seeded(session, authed_client, make_person, make_invite):
    """`authed_client`'s account holding one of everything AM-11 lists, plus every secret AM-12
    keeps out of the file, each a value the test can look for in the response."""
    user = authed_client.user
    own = (await session.execute(select(Session).where(Session.user_id == user.id))).scalar_one()
    other_id = tokens.new_session_id()
    await session_repo.create(
        session,
        session_id=other_id,
        user_id=user.id,
        ttl_days=30,
        user_agent="Firefox",
        ip="203.0.113.7",
    )
    # Expired: not a browser signed in, so not in the file (CONTEXT.md **Data export**).
    expired_id = tokens.new_session_id()
    await session_repo.create(
        session, session_id=expired_id, user_id=user.id, ttl_days=-1, user_agent=None, ip=None
    )

    settings_row = await user_settings_repo.create_if_absent(
        session,
        user_id=user.id,
        ical_token="ical-secret-" + tokens.new_session_id(),
        unsubscribe_token="unsub-secret-" + tokens.new_session_id(),
    )

    await make_person(id=287, name="Brad Pitt")
    await follow_repo.create(
        session, user_id=user.id, entity_type="person", entity_id="287", source="manual"
    )
    film = await add_film(session, tmdb_id=550, title="Fight Club")
    await follow_repo.create(
        session, user_id=user.id, entity_type="title", entity_id=str(film.id), source="tmdb_import"
    )

    job = await import_job_repo.create(
        session, user_id=user.id, source="tmdb", rows_total=1, tmdb_username="reader"
    )
    await import_candidate_repo.add(
        session,
        job_id=job.id,
        film_id=film.id,
        tmdb_id=film.tmdb_id,
        title=film.title,
        headline_release=None,
    )
    tmdb_request_token = "tmdb-secret-" + tokens.new_session_id()
    await tmdb_auth_repo.create(session, request_token=tmdb_request_token, user_id=user.id)

    event = Event(
        film_id=film.id,
        event_type="release_date",
        confidence="confirmed",
        provenance="catalog",
        occurred_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    session.add(event)
    await session.flush()
    session.add(
        Notification(
            user_id=user.id,
            event_id=event.id,
            kind="digest",
            channel="email",
            status="failed",
            error="provider-error-secret",
        )
    )

    session.add(LoginAttempt(email=user.email, ip="198.51.100.4"))
    email_token = "email-secret-" + tokens.new_session_id()
    await email_token_repo.create(
        session,
        token=email_token,
        user_id=user.id,
        purpose="email_change",
        new_email="new@example.com",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    await session.execute(update(User).where(User.id == user.id).values(onboarded_at=ONBOARDED_AT))

    waitlist_remove_token = "waitlist-secret-" + tokens.new_waitlist_remove_token()
    session.add(WaitlistEntry(user_id=user.id, remove_token=waitlist_remove_token))

    code = await make_invite()
    await session.execute(
        update(Invite)
        .where(Invite.code == code)
        .values(consumed_by_user_id=user.id, consumed_at=datetime.now(UTC))
    )
    await session.commit()

    return {
        "code": code,
        "secrets": {
            "password_hash": user.password_hash,
            "own_session": own.id,
            "other_session": other_id,
            "expired_session": expired_id,
            "ical_token": settings_row.ical_token,
            "unsubscribe_token": settings_row.unsubscribe_token,
            "email_token": email_token,
            "tmdb_request_token": tmdb_request_token,
            "csrf_token": authed_client.headers["X-CSRF-Token"],
            "notification_error": "provider-error-secret",
            "waitlist_remove_token": waitlist_remove_token,
        },
    }


async def test_the_export_is_a_json_attachment_that_is_not_stored(authed_client):
    # Sent from the web app's origin, as the browser sends it: that is where the filename has
    # to be readable (NEU-2605).
    origin = get_settings().cors_allowed_origins[0]
    r = await authed_client.post("/me/export", json=BODY, headers={"Origin": origin})

    assert r.status_code == 200
    assert r.headers["content-type"] == "application/json"
    today = datetime.now(UTC).date().isoformat()
    assert (
        r.headers["content-disposition"] == f'attachment; filename="backlotter-export-{today}.json"'
    )
    assert r.headers["cache-control"] == "no-store"
    # The app is another origin, where `Content-Disposition` is hidden from its scripts unless
    # CORS exposes it; without it the saved file loses its name.
    assert r.headers["access-control-allow-origin"] == origin
    assert "content-disposition" in r.headers["access-control-expose-headers"].lower()
    assert set(r.json()) == SECTIONS


async def test_a_seeded_account_gets_every_section_and_no_secret(authed_client, session, seeded):
    """One seed, one export, both halves of the contract: every AM-11 section populated, and
    none of the AM-12 values — every credential seeded, WL-22's remove token among them, and
    the provider's error text — anywhere in the serialised response."""
    user = authed_client.user

    r = await authed_client.post("/me/export", json=BODY)

    assert r.status_code == 200
    for name, value in seeded["secrets"].items():
        assert value not in r.text, name
    doc = r.json()

    assert doc["schema_version"] == 1
    assert doc["account"]["id"] == str(user.id)
    assert doc["account"]["email"] == user.email
    assert set(doc["account"]) == {
        "id",
        "email",
        "display_name",
        "is_admin",
        "created_at",
        "email_verified_at",
        "entitled_until",
        "purge_after",
        "onboarded_at",
    }
    # The raw date, as for the other timestamps (IO-7, AM-11).
    assert datetime.fromisoformat(doc["account"]["onboarded_at"]) == ONBOARDED_AT
    assert set(doc["settings"]) == {"digest_cadence", "created_at", "updated_at"}
    assert {(f["entity_type"], f["name"], f["source"]) for f in doc["follows"]} == {
        ("person", "Brad Pitt", "manual"),
        ("title", "Fight Club", "tmdb_import"),
    }
    [job] = doc["imports"]
    assert job["source"] == "tmdb" and job["tmdb_username"] == "reader"
    assert job["candidates"] == [{"tmdb_id": 550, "title": "Fight Club", "selected": True}]
    [note] = doc["notifications"]
    assert set(note) == {"event_id", "kind", "channel", "status", "created_at", "sent_at"}
    assert note["status"] == "failed"
    assert len(doc["sessions"]) == 2
    assert {s["ip"] for s in doc["sessions"]} == {None, "203.0.113.7"}
    assert set(doc["sessions"][0]) == {
        "id",
        "user_agent",
        "ip",
        "created_at",
        "last_seen_at",
        "expires_at",
    }
    assert doc["sign_in_attempts"] == [
        {"attempted_at": doc["sign_in_attempts"][0]["attempted_at"], "ip": "198.51.100.4"}
    ]
    [request] = doc["email_requests"]
    assert request["purpose"] == "email_change" and request["new_email"] == "new@example.com"
    assert [i["code"] for i in doc["invites"]] == [seeded["code"]]
    entry = (
        await session.execute(select(WaitlistEntry).where(WaitlistEntry.user_id == user.id))
    ).scalar_one()
    assert doc["waitlist"] == {"joined_at": doc["waitlist"]["joined_at"]}
    assert datetime.fromisoformat(doc["waitlist"]["joined_at"]) == entry.created_at


async def test_the_subscription_is_exported_field_by_field(
    authed_client, session, make_subscription
):
    """NEU-3441. Every value differs from the others, so a field filled from the wrong column
    fails."""
    subscription = await make_subscription(
        authed_client.user,
        paid_until=datetime(2026, 7, 18, tzinfo=UTC),
        status="trialing",
        plan="annual",
    )
    subscription.started_at = datetime(2026, 7, 1, tzinfo=UTC)
    subscription.trial_end = datetime(2026, 7, 15, tzinfo=UTC)
    subscription.current_period_end = datetime(2026, 7, 16, tzinfo=UTC)
    subscription.cancel_at_period_end = True
    subscription.unit_amount = 4000
    subscription.other_stripe_customer_ids = ["cus_earlier"]
    await session.commit()

    r = await authed_client.post("/me/export", json=BODY)

    assert r.json()["subscription"] == {
        "plan": "annual",
        "status": "trialing",
        "started_at": "2026-07-01T00:00:00Z",
        "trial_end": "2026-07-15T00:00:00Z",
        "current_period_end": "2026-07-16T00:00:00Z",
        "cancel_at_period_end": True,
        "paid_until": "2026-07-18T00:00:00Z",
        "unit_amount": 4000,
        "stripe_customer_id": subscription.stripe_customer_id,
        "other_stripe_customer_ids": ["cus_earlier"],
        "stripe_subscription_id": subscription.stripe_subscription_id,
    }


async def test_an_account_without_settings_a_waitlist_entry_or_a_subscription_gets_nulls(
    authed_client, session
):
    r = await authed_client.post("/me/export", json=BODY)

    assert r.json()["settings"] is None
    assert r.json()["waitlist"] is None
    assert r.json()["subscription"] is None
    count = await session.scalar(
        select(func.count())
        .select_from(UserSettings)
        .where(UserSettings.user_id == authed_client.user.id)
    )
    assert count == 0


async def test_a_follow_the_catalog_cannot_name_has_a_null_name(authed_client, session):
    await follow_repo.create(
        session,
        user_id=authed_client.user.id,
        entity_type="person",
        entity_id="999999",
        source="manual",
    )
    await session.commit()

    [follow] = (await authed_client.post("/me/export", json=BODY)).json()["follows"]

    assert follow["entity_id"] == "999999"
    assert follow["name"] is None


async def test_a_follow_carries_when_it_was_made_live(authed_client, session):
    """`live_at` is the one thing stored about which follows are live (FT-6), so the account's
    own record of a follow carries it beside `created_at`."""
    followed = datetime(2026, 10, 1, 12, tzinfo=UTC)
    made_live = datetime(2026, 11, 5, 9, tzinfo=UTC)
    session.add(
        Follow(
            user_id=authed_client.user.id,
            entity_type="person",
            entity_id="287",
            source="manual",
            created_at=followed,
            live_at=made_live,
        )
    )
    await session.commit()

    [follow] = (await authed_client.post("/me/export", json=BODY)).json()["follows"]

    assert set(follow) == {"entity_type", "entity_id", "name", "source", "created_at", "live_at"}
    assert datetime.fromisoformat(follow["created_at"]) == followed
    assert datetime.fromisoformat(follow["live_at"]) == made_live


async def test_a_wrong_password_is_401(authed_client):
    r = await authed_client.post("/me/export", json={"current_password": "not-the-password"})

    assert r.status_code == 401
    assert r.json()["detail"] == "invalid_credentials"


async def test_a_request_without_the_csrf_header_is_refused(authed_client, session):
    """The session and CSRF cookies `authed_client` holds, without the header that echoes the
    token: what a cross-site form post would send."""
    own = (
        await session.execute(select(Session).where(Session.user_id == authed_client.user.id))
    ).scalar_one()
    csrf = authed_client.headers["X-CSRF-Token"]
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"cookie": f"upmovies_session={own.id}; csrf_token={csrf}"},
    ) as c:
        r = await c.post("/me/export", json=BODY)

    assert r.status_code == 403


async def test_an_unentitled_account_can_export(authed_client):
    # `authed_client` holds no grant (D-37), and AM-3 opens the page to every account.
    assert authed_client.user.entitled_until is None
    r = await authed_client.post("/me/export", json=BODY)
    assert r.status_code == 200


async def test_the_route_is_limited_on_its_own_bucket(authed_client):
    """The suite runs with the limiter off; this turns it on with a two-request bucket."""
    settings = get_settings().model_copy(
        update={"rate_limit_enabled": True, "rate_limit_export": "2/1"}
    )
    store = MemoryStore(clock=lambda: 1000.0)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_rate_limit_store] = lambda: store
    try:
        statuses = [(await authed_client.post("/me/export", json=BODY)) for _ in range(3)]
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_rate_limit_store, None)

    assert [r.status_code for r in statuses] == [200, 200, 429]
    assert statuses[2].json()["bucket"] == "export"
