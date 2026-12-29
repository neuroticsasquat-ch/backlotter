"""Delivering Stripe's events to `POST /billing/webhook`, signed as Stripe signs them."""

import json
import time
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from stripe import WebhookSignature

from tests.fixtures.stripe import PERIOD_START, stripe_object, ts
from upmovies.billing.gateway import StripeGateway
from upmovies.config import get_settings
from upmovies.main import app

STRIPE_API = "https://api.stripe.com/v1"
WEBHOOK_SECRET = "webhook-secret-under-test"
SUPPORT_EMAIL = "Support <support@example.com>"
# Not the default, so a test shows the setting is what counts.
GRACE = timedelta(days=5)
EVENT_AT = PERIOD_START + timedelta(hours=1)


@pytest.fixture
async def stripe_webhook_client(session, monkeypatch) -> AsyncIterator[AsyncClient]:
    """A client whose app reaches Stripe through the real gateway. The test mocks Stripe's API
    with respx."""
    settings = get_settings().model_copy(
        update={
            "stripe_secret_key": SecretStr("stripe-key-under-test"),
            "stripe_webhook_secret": SecretStr(WEBHOOK_SECRET),
            "billing_grace_days": GRACE.days,
            "support_email": SUPPORT_EMAIL,
        }
    )
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    monkeypatch.setattr("upmovies.billing.gateway.MAX_NETWORK_RETRIES", 0)
    async with StripeGateway(settings) as gateway:
        app.state.stripe = gateway
        # A failure must be read as the 500 Stripe would get.
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="https://test") as c:
            yield c
    app.state.stripe = None


def an_event(
    event_type: str, payload: dict[str, Any], *, at: datetime = EVENT_AT, id: str | None = None
) -> dict[str, Any]:
    return stripe_object(
        "event",
        id=id or f"evt_{event_type}",
        type=event_type,
        created=ts(at),
        data={"object": payload},
    )


async def deliver(
    client: AsyncClient, event: dict[str, Any], *, secret: str = WEBHOOK_SECRET
) -> httpx.Response:
    body = json.dumps(event)
    signature = WebhookSignature.generate_signature_header(body, secret, timestamp=int(time.time()))
    return await client.post(
        "/billing/webhook", content=body, headers={"Stripe-Signature": signature}
    )
