"""POST /admin/debug/raise-test-error — the NEU-1590 test-error trigger."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
import sentry_sdk
from httpx import ASGITransport, AsyncClient
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from upmovies.config import get_settings
from upmovies.main import app
from upmovies.pagination import encode_cursor
from upmovies.routers.debug_admin import TelemetryTestError


def _admin_header() -> dict[str, str]:
    return {"Authorization": f"Bearer {get_settings().admin_token.get_secret_value()}"}


@pytest.fixture
async def client(session):
    """Depends on `session` so the conftest truncate teardown runs after each test."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        yield c


@pytest.fixture
def sentry_events():
    """A live Sentry client whose `before_send` keeps every event and drops it, so nothing
    leaves the process. Closed afterwards so no later test runs with an initialised SDK."""
    events: list[dict] = []

    def keep(event, hint):
        events.append(event)
        return None

    sentry_sdk.init(
        dsn="https://public@bugsink.invalid/1",
        integrations=[StarletteIntegration(), FastApiIntegration()],
        default_integrations=False,
        before_send=keep,
        release="test-sha",
        environment="test",
    )
    try:
        yield events
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.init()


async def test_requires_admin_token(client):
    assert (await client.post("/admin/debug/raise-test-error")).status_code == 401


async def test_raises_its_own_exception_type(client):
    with pytest.raises(TelemetryTestError, match="upmovies.debug.raise-test-error"):
        await client.post("/admin/debug/raise-test-error", headers=_admin_header())


async def test_is_reported_to_sentry_with_release_and_environment(client, sentry_events):
    with pytest.raises(TelemetryTestError):
        await client.post("/admin/debug/raise-test-error", headers=_admin_header())
    [event] = sentry_events
    [exc] = event["exception"]["values"]
    assert exc["type"] == "TelemetryTestError"
    assert event["release"] == "test-sha"
    assert event["environment"] == "test"


async def test_cursor_requires_admin_token(client):
    assert (await client.get("/admin/debug/cursor", params={"cursor": "x"})).status_code == 401


async def test_cursor_rejects_a_token_pagination_did_not_mint(client):
    response = await client.get(
        "/admin/debug/cursor", params={"cursor": "x"}, headers=_admin_header()
    )
    assert response.status_code == 400
    assert response.json() == {"detail": "invalid_cursor"}


async def test_cursor_describes_a_token_pagination_minted(client):
    """`decode_cursor` only returns aware sort keys, so the age is measured against an aware now
    (a naive `datetime.now()` raised TypeError and answered 500)."""
    sort_key = datetime(2026, 12, 1, tzinfo=UTC)
    row_id = UUID("00000000-0000-4000-8000-000000000000")
    response = await client.get(
        "/admin/debug/cursor",
        params={"cursor": encode_cursor(sort_key, row_id)},
        headers=_admin_header(),
    )
    assert response.status_code == 200
    body = response.json()
    assert datetime.fromisoformat(body["sort_key"]) == sort_key
    assert body["row_id"] == str(row_id)
    assert body["age_seconds"] == pytest.approx(
        (datetime.now(UTC) - sort_key).total_seconds(), abs=60
    )
