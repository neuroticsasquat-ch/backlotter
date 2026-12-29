"""`POST /billing/webhook` without a Stripe gateway answers 503 and reports nothing.

Every deployment until launch has no `STRIPE_SECRET_KEY`, and anyone can post to the webhook.
Sentry's FastAPI integration reports each raised 5xx `HTTPException`, so the refusal must not
be one, or every stray post is an error report in Bugsink. A fresh app, because the integration
patches the exception middleware as it is built, and the suite's `app` was built long ago."""

from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
import sentry_sdk
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration
from sentry_sdk.transport import Transport

from upmovies.deps import get_session
from upmovies.routers import billing


class _Capture(Transport):
    def __init__(self, events: list[dict[str, Any]]) -> None:
        super().__init__()
        self.events = events

    def capture_envelope(self, envelope: Envelope) -> None:
        self.events.extend(
            item.payload.json
            for item in envelope.items
            if item.type == "event" and item.payload.json
        )


@pytest.fixture
def reported() -> Iterator[list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    sentry_sdk.init(
        dsn="https://key@bugsink.example/1",
        transport=_Capture(events),
        default_integrations=False,
        integrations=[StarletteIntegration(), FastApiIntegration()],
    )
    try:
        yield events
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)


async def _no_session() -> AsyncIterator[None]:
    yield None


async def test_an_unconfigured_webhook_is_a_503_that_reports_nothing(reported):
    app = FastAPI()
    app.include_router(billing.router)
    app.state.stripe = None
    app.dependency_overrides[get_session] = _no_session

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post("/billing/webhook", content=b"{}")
    sentry_sdk.flush()

    assert (r.status_code, r.json()) == (503, {"detail": "billing_unconfigured"})
    assert reported == []
