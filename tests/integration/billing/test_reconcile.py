"""The daily reconcile (NEU-3413, SB-18), run as the purge job runs it: every subscription the
mirror holds as not ended is read from Stripe and applied, and a repair that moved anyone's access
fails the run.

Stripe is `Stripe` below, served over respx through the real gateway."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
import respx
from pydantic import SecretStr
from sqlalchemy import literal_column, select

from tests.fixtures.stripe import PERIOD_END, PERIOD_START, stripe_object
from tests.fixtures.stripe.webhook import STRIPE_API
from upmovies import pipeline_run
from upmovies.app.models import User
from upmovies.billing.models import Subscription
from upmovies.config import Settings, get_settings
from upmovies.ingest.models import IngestRun
from upmovies.ingest.runs import create_run


class Stripe:
    """The subscriptions Stripe holds, by ID. One it does not hold is a 404, and while it is
    `down` every call is a 500."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.down = False
        self.retrieve = router.get(path__startswith="/subscriptions/").mock(
            side_effect=self._answer
        )

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(500, json={"error": {"type": "api_error"}})
        id = request.url.path.rsplit("/", 1)[-1]
        if id not in self.subscriptions:
            return httpx.Response(
                404, json={"error": {"type": "invalid_request_error", "code": "resource_missing"}}
            )
        return httpx.Response(200, json=self.subscriptions[id])


@pytest.fixture
def stripe(monkeypatch) -> Iterator[Stripe]:
    monkeypatch.setattr("upmovies.billing.gateway.MAX_NETWORK_RETRIES", 0)
    with respx.mock(base_url=STRIPE_API, assert_all_called=False) as router:
        yield Stripe(router)


@pytest.fixture
def settings() -> Settings:
    return get_settings().model_copy(update={"stripe_secret_key": SecretStr("key-under-test")})


@pytest.fixture
def subscriber(session, make_user, make_subscription, stripe):
    """An account whose mirror and whose subscription in Stripe agree: active, paid to
    `PERIOD_END`. `in_stripe` changes Stripe's side, and `unknown` leaves it out of Stripe."""

    async def _make(name: str, *, unknown: bool = False, **in_stripe: Any) -> User:
        user = await make_user(email=f"{name}@example.com")
        mirror = await make_subscription(user, paid_until=PERIOD_END)
        mirror.stripe_customer_id = f"cus_{name}"
        mirror.stripe_subscription_id = f"sub_{name}"
        mirror.current_period_end = PERIOD_END
        mirror.started_at = PERIOD_START
        mirror.unit_amount = 400
        user.entitled_until = PERIOD_END
        await session.commit()
        if not unknown:
            stripe.subscriptions[f"sub_{name}"] = stripe_object(
                "subscription",
                **{
                    "id": f"sub_{name}",
                    "customer": f"cus_{name}",
                    "latest_invoice": stripe_object("invoice"),
                    **in_stripe,
                },
            )
        return user

    return _make


async def _purge_job(session, settings: Settings) -> IngestRun:
    run_id: UUID = await create_run(session, kind="purge")
    await session.commit()
    await pipeline_run.run_purge_stage(run_id, settings)
    return await session.get_one(IngestRun, run_id, populate_existing=True)


async def _mirror(session, user_id: UUID) -> Subscription:
    return (
        await session.execute(
            select(Subscription).where(Subscription.user_id == user_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()


async def _row_versions(session) -> list[tuple]:
    """Which transaction last wrote each account and mirror row."""
    xmin = literal_column('"user".xmin::text'), literal_column("subscription.xmin::text")
    rows = await session.execute(
        select(User.email, *xmin).join(Subscription, Subscription.user_id == User.id)
    )
    return sorted(tuple(row) for row in rows)


async def test_a_cancellation_the_mirror_missed_ends_access_and_fails_the_run(
    session, settings, subscriber
):
    user = await subscriber("missed", status="canceled")
    await subscriber("agrees")
    started = datetime.now(UTC)

    run = await _purge_job(session, settings)

    assert (await _mirror(session, user.id)).status == "canceled"
    await session.refresh(user)
    assert user.entitled_until is not None
    assert started <= user.entitled_until <= datetime.now(UTC)
    assert run.status == "failed"
    assert run.error == "reconcile changed the access of 1 account(s) to match Stripe"
    assert run.detail == (
        "purge: 0 accounts, 0 unverified accounts, 0 sessions, 0 failed; "
        "reconcile: 2 checked, 1 repaired, 0 failed; "
        "renewal notices: 0 sent, 0 late, 0 failed"
    )


async def test_a_renewal_the_mirror_missed_gives_access_back(session, settings, subscriber):
    user = await subscriber("renewed")
    mirror = await _mirror(session, user.id)
    lapsed = datetime.now(UTC) - timedelta(days=1)
    mirror.paid_until = mirror.current_period_end = user.entitled_until = lapsed
    await session.commit()

    run = await _purge_job(session, settings)

    await session.refresh(user)
    assert user.entitled_until == PERIOD_END
    assert run.status == "failed"


async def test_with_every_row_in_agreement_the_run_succeeds_and_nothing_is_written(
    session, settings, subscriber, stripe
):
    await subscriber("one")
    await subscriber("two")
    before = await _row_versions(session)

    run = await _purge_job(session, settings)

    assert stripe.retrieve.call_count == 2
    assert await _row_versions(session) == before
    assert (run.status, run.error) == ("succeeded", None)
    assert run.detail == (
        "purge: 0 accounts, 0 unverified accounts, 0 sessions, 0 failed; "
        "reconcile: 2 checked, 0 repaired, 0 failed; "
        "renewal notices: 0 sent, 0 late, 0 failed"
    )


@pytest.mark.parametrize("status", ["past_due", "unpaid", "paused", "incomplete"])
async def test_a_repair_is_reported_once(session, settings, subscriber, status):
    """These statuses give a date worked out from when they were seen, which must not move with
    each run."""
    await subscriber("lapsed", status=status)
    assert (await _purge_job(session, settings)).status == "failed"
    before = await _row_versions(session)

    run = await _purge_job(session, settings)

    assert run.status == "succeeded"
    assert await _row_versions(session) == before


async def test_without_a_stripe_key_the_step_is_skipped(session, settings, subscriber, stripe):
    user = await subscriber("missed", status="canceled")

    run = await _purge_job(session, settings.model_copy(update={"stripe_secret_key": None}))

    assert not stripe.retrieve.called
    await session.refresh(user)
    assert user.entitled_until == PERIOD_END
    assert (run.status, run.detail) == (
        "succeeded",
        "purge: 0 accounts, 0 unverified accounts, 0 sessions, 0 failed",
    )


async def test_a_correction_that_moves_nobodys_access_does_not_fail_the_run(
    session, settings, subscriber
):
    """The paid side falls, and a longer comp keeps the date where it was."""
    user = await subscriber("comped", status="canceled")
    user.comp_until = user.entitled_until = PERIOD_END + timedelta(days=1)
    await session.commit()

    run = await _purge_job(session, settings)

    assert (await _mirror(session, user.id)).status == "canceled"
    await session.refresh(user)
    assert user.entitled_until == PERIOD_END + timedelta(days=1)
    assert run.status == "succeeded"


@pytest.mark.parametrize("status", ["canceled", "incomplete_expired"])
async def test_an_ended_subscription_is_not_read_again(
    session, settings, subscriber, stripe, status
):
    user = await subscriber("ended")
    (await _mirror(session, user.id)).status = status
    await session.commit()

    run = await _purge_job(session, settings)

    assert not stripe.retrieve.called
    assert run.status == "succeeded"


async def test_a_stripe_error_on_one_row_fails_the_run_and_not_the_other_rows(
    session, settings, subscriber
):
    unknown = await subscriber("unknown", unknown=True)
    missed = await subscriber("missed", status="canceled")

    run = await _purge_job(session, settings)

    await session.refresh(unknown)
    await session.refresh(missed)
    assert unknown.entitled_until == PERIOD_END
    assert missed.entitled_until is not None and missed.entitled_until < PERIOD_START
    assert (run.status, run.items_failed) == ("failed", 1)
    assert run.error == (
        "reconcile changed the access of 1 account(s) to match Stripe; "
        "1 subscription(s) could not be reconciled"
    )


async def test_a_stripe_outage_stops_the_step(session, settings, subscriber, stripe):
    """Each call can take half a minute to fail, and the job has a time limit."""
    for name in ("one", "two", "three"):
        await subscriber(name)
    stripe.down = True

    run = await _purge_job(
        session, settings.model_copy(update={"ingest_consecutive_failure_threshold": 2})
    )

    assert stripe.retrieve.call_count == 2
    assert run.status == "failed"
    assert run.error == (
        "2 subscription(s) could not be reconciled; "
        "reconcile aborted after 2 consecutive failures, 1 not checked"
    )


async def test_subscriptions_stripe_does_not_know_do_not_stop_the_step(
    session, settings, subscriber
):
    """Rows a test-mode key left behind, say. They must not keep the others from being checked."""
    for name in ("one", "two"):
        await subscriber(name, unknown=True)
    await subscriber("known")

    run = await _purge_job(
        session, settings.model_copy(update={"ingest_consecutive_failure_threshold": 2})
    )

    assert run.detail is not None
    assert "reconcile: 1 checked, 0 repaired, 2 failed" in run.detail
    assert run.error == "2 subscription(s) could not be reconciled"
