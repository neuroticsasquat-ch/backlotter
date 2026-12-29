"""`POST /billing/webhook` (NEU-3409): Stripe's events become the mirror row and the account's
access. Stripe is a set of objects (`Stripe` below) served over respx through the real gateway,
so what a handler re-fetches can differ from what its event carried."""

import json
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from stripe import WebhookSignature

from tests.fixtures.stripe import PERIOD_END, PERIOD_START, stripe_object, ts
from upmovies.app.models import User
from upmovies.billing.gateway import StripeGateway
from upmovies.billing.models import StripeEvent, Subscription
from upmovies.config import get_settings
from upmovies.main import app

STRIPE_API = "https://api.stripe.com/v1"
WEBHOOK_SECRET = "webhook-secret-under-test"
# Not the default, so a test shows the setting is what counts.
GRACE = timedelta(days=5)
FAILED_AT = PERIOD_START + timedelta(hours=1)


class Stripe:
    """What Stripe holds now. A test changes it, then delivers the events that report it."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.subscription = stripe_object("subscription", latest_invoice=stripe_object("invoice"))
        self.charge = stripe_object("charge")
        self.paid_invoices = [stripe_object("invoice")]
        self.retrieve = router.get("/subscriptions/sub_1").mock(
            side_effect=lambda _: httpx.Response(200, json=self.subscription)
        )
        self.cancel = router.delete("/subscriptions/sub_1").mock(side_effect=self._cancel)
        router.get("/charges/ch_1").mock(
            side_effect=lambda _: httpx.Response(200, json=self.charge)
        )
        self.list_invoices = router.get("/invoices").mock(
            side_effect=lambda _: httpx.Response(
                200, json={"object": "list", "data": self.paid_invoices, "has_more": False}
            )
        )

    def _cancel(self, _: httpx.Request) -> httpx.Response:
        self.subscription["status"] = "canceled"
        return httpx.Response(200, json=self.subscription)

    def renewal_failed(self) -> None:
        """The renewal of the period from `PERIOD_START` was finalized and its charge failed."""
        self.subscription["status"] = "past_due"


@pytest.fixture
def stripe() -> Iterator[Stripe]:
    with respx.mock(base_url=STRIPE_API, assert_all_called=False) as router:
        yield Stripe(router)


@pytest.fixture
async def client(session, monkeypatch) -> AsyncIterator[AsyncClient]:
    settings = get_settings().model_copy(
        update={
            "stripe_secret_key": SecretStr("stripe-key-under-test"),
            "stripe_webhook_secret": SecretStr(WEBHOOK_SECRET),
            "billing_grace_days": GRACE.days,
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


@pytest.fixture
async def subscriber(session, make_user, make_subscription) -> User:
    """An account whose subscription is `sub_1`, paid to the end of its period."""
    user = await make_user(email="subscriber@example.com")
    mirror = await make_subscription(user, paid_until=PERIOD_END)
    mirror.stripe_subscription_id, mirror.stripe_customer_id = "sub_1", "cus_1"
    user.entitled_until = PERIOD_END
    await session.commit()
    return user


def an_event(
    event_type: str, payload: dict[str, Any], *, at: datetime = FAILED_AT, id: str | None = None
) -> dict[str, Any]:
    return stripe_object(
        "event",
        id=id or f"evt_{event_type}",
        type=event_type,
        created=ts(at),
        data={"object": payload},
    )


# What the payload says about the subscription is always this, and always stale: active, renewing.
def subscription_event(kind: str = "updated", **kwargs: Any) -> dict[str, Any]:
    return an_event(f"customer.subscription.{kind}", stripe_object("subscription"), **kwargs)


def payment_failed(*, attempt: int = 1, **kwargs: Any) -> dict[str, Any]:
    invoice = stripe_object("invoice", status="open", attempt_count=attempt)
    return an_event("invoice.payment_failed", invoice, **kwargs)


def invoice_paid(**kwargs: Any) -> dict[str, Any]:
    return an_event("invoice.paid", stripe_object("invoice"), **kwargs)


def refunded(**kwargs: Any) -> dict[str, Any]:
    return an_event("charge.refunded", stripe_object("charge", refunded=True), **kwargs)


def disputed(**kwargs: Any) -> dict[str, Any]:
    return an_event("charge.dispute.created", stripe_object("dispute"), **kwargs)


async def deliver(
    client: AsyncClient, event: dict[str, Any], *, secret: str = WEBHOOK_SECRET
) -> httpx.Response:
    body = json.dumps(event)
    signature = WebhookSignature.generate_signature_header(body, secret, timestamp=int(time.time()))
    return await client.post(
        "/billing/webhook", content=body, headers={"Stripe-Signature": signature}
    )


async def mirror_of(session, user: User) -> Subscription:
    """The account's mirror row as committed, with `user` reloaded beside it."""
    await session.rollback()
    await session.refresh(user)
    mirror = await session.scalar(
        select(Subscription)
        .where(Subscription.user_id == user.id)
        .execution_options(populate_existing=True)
    )
    assert mirror is not None
    return mirror


async def handled(session) -> list[str]:
    return list(await session.scalars(select(StripeEvent.id).order_by(StripeEvent.id)))


# --- SB-11: what each status gives ----------------------------------------------


@pytest.mark.parametrize(
    ("status", "changes", "ends_at_period_end"),
    [
        pytest.param("trialing", {"trial_end": ts(PERIOD_END)}, False, id="trialing"),
        pytest.param("active", {}, False, id="active"),
        pytest.param("active", {"cancel_at_period_end": True}, True, id="cancelled in Stripe"),
        # What the Customer Portal sets on a subscription in flexible billing mode.
        pytest.param("active", {"cancel_at": ts(PERIOD_END)}, True, id="cancelled in the portal"),
    ],
)
async def test_a_paid_subscription_gives_access_to_the_end_of_its_period(
    client, session, stripe, subscriber, status, changes, ends_at_period_end
):
    mirror = await mirror_of(session, subscriber)
    mirror.paid_until = subscriber.entitled_until = PERIOD_START
    await session.commit()
    stripe.subscription.update(status=status, **changes)

    r = await deliver(client, subscription_event())

    assert r.status_code == 200
    mirror = await mirror_of(session, subscriber)
    assert mirror.status == status
    assert mirror.paid_until == PERIOD_END
    assert subscriber.entitled_until == PERIOD_END
    assert mirror.current_period_end == PERIOD_END
    assert mirror.cancel_at_period_end is ends_at_period_end
    assert mirror.trial_end == (PERIOD_END if status == "trialing" else None)


async def test_a_past_due_subscription_keeps_access_for_the_grace_period(
    client, session, stripe, subscriber
):
    stripe.renewal_failed()

    r = await deliver(client, payment_failed(at=FAILED_AT))

    assert r.status_code == 200
    mirror = await mirror_of(session, subscriber)
    assert (mirror.status, mirror.past_due_since) == ("past_due", FAILED_AT)
    assert mirror.paid_until == FAILED_AT + GRACE
    assert subscriber.entitled_until == FAILED_AT + GRACE


@pytest.mark.parametrize("status", ["canceled", "unpaid", "incomplete_expired", "paused"])
async def test_an_ended_subscription_ends_access_when_it_is_seen(
    client, session, stripe, subscriber, status
):
    stripe.subscription["status"] = status

    before = datetime.now(UTC)
    r = await deliver(client, subscription_event("deleted"))
    after = datetime.now(UTC)

    assert r.status_code == 200
    mirror = await mirror_of(session, subscriber)
    assert mirror.status == status
    assert mirror.paid_until is not None
    assert before <= mirror.paid_until <= after
    assert subscriber.entitled_until == mirror.paid_until

    # Hearing of the same end again does not move it.
    await deliver(client, subscription_event("updated"))
    assert (await mirror_of(session, subscriber)).paid_until == subscriber.entitled_until
    assert subscriber.entitled_until <= after


async def test_a_subscription_that_never_gave_access_still_has_given_none(
    client, session, stripe, subscriber
):
    mirror = await mirror_of(session, subscriber)
    mirror.paid_until = subscriber.entitled_until = None
    await session.commit()
    stripe.subscription["status"] = "incomplete"

    await deliver(client, subscription_event("created"))

    assert (await mirror_of(session, subscriber)).paid_until is None
    assert subscriber.entitled_until is None


async def test_a_status_stripe_adds_later_neither_extends_nor_ends_access(
    client, session, stripe, subscriber
):
    stripe.subscription["status"] = "hibernating"

    assert (await deliver(client, subscription_event())).status_code == 200

    mirror = await mirror_of(session, subscriber)
    assert (mirror.status, mirror.paid_until) == ("hibernating", PERIOD_END)


async def test_the_plan_is_read_from_the_price_and_not_its_id(client, session, stripe, subscriber):
    """An annual price nothing in the settings names: one that has since been replaced."""
    price = stripe.subscription["items"]["data"][0]["price"]
    price["id"], price["recurring"]["interval"] = "price_annual_2098", "year"

    await deliver(client, subscription_event())

    assert (await mirror_of(session, subscriber)).plan == "annual"


# --- a failed renewal -----------------------------------------------------------


async def test_a_failed_attempt_by_hand_does_not_restart_the_grace_period(
    client, session, stripe, subscriber
):
    """Stripe leaves `attempt_count` at 1 for an attempt outside its own retry schedule."""
    stripe.renewal_failed()
    await deliver(client, payment_failed(at=FAILED_AT, id="evt_first"))

    await deliver(client, payment_failed(at=FAILED_AT + timedelta(days=2), id="evt_by_hand"))

    assert (await mirror_of(session, subscriber)).paid_until == FAILED_AT + GRACE


async def test_a_failed_retry_does_not_restart_the_grace_period(
    client, session, stripe, subscriber
):
    stripe.renewal_failed()
    await deliver(client, payment_failed(at=FAILED_AT, id="evt_first"))

    await deliver(
        client, payment_failed(attempt=2, at=FAILED_AT + timedelta(days=3), id="evt_retry")
    )

    assert (await mirror_of(session, subscriber)).paid_until == FAILED_AT + GRACE


async def test_a_paid_invoice_ends_the_grace_period(client, session, stripe, subscriber):
    stripe.renewal_failed()
    await deliver(client, payment_failed())
    stripe.subscription["status"] = "active"

    await deliver(client, invoice_paid())

    mirror = await mirror_of(session, subscriber)
    assert (mirror.status, mirror.past_due_since) == ("active", None)
    assert mirror.paid_until == subscriber.entitled_until == PERIOD_END


@pytest.mark.parametrize(
    "event",
    [
        pytest.param(subscription_event(), id="the update arrives first"),
        pytest.param(
            payment_failed(attempt=2, at=FAILED_AT + timedelta(days=3)), id="only a retry is heard"
        ),
    ],
)
async def test_without_the_first_failure_the_grace_period_counts_from_the_renewal(
    client, session, stripe, subscriber, event
):
    """The fixture's invoice was finalized, and so first charged, at the period's start."""
    stripe.renewal_failed()

    await deliver(client, event)

    mirror = await mirror_of(session, subscriber)
    assert mirror.past_due_since is None
    assert mirror.paid_until == PERIOD_START + GRACE


# --- refunds and disputes -------------------------------------------------------


@pytest.mark.parametrize("event", [refunded(), disputed()], ids=["full refund", "dispute"])
async def test_losing_the_latest_charge_cancels_and_ends_access_now(
    client, session, stripe, subscriber, event
):
    stripe.charge.update(refunded=event["type"] == "charge.refunded")

    before = datetime.now(UTC)
    r = await deliver(client, event)
    after = datetime.now(UTC)

    assert r.status_code == 200
    assert stripe.cancel.call_count == 1
    assert "prorate=false" in str(stripe.cancel.calls.last.request.url)
    mirror = await mirror_of(session, subscriber)
    assert mirror.status == "canceled"
    assert mirror.paid_until is not None
    assert before <= mirror.paid_until <= after
    assert subscriber.entitled_until == mirror.paid_until


async def test_a_partial_refund_changes_nothing(client, session, stripe, subscriber):
    stripe.charge.update(amount_refunded=100, refunded=False)

    assert (await deliver(client, refunded())).status_code == 200

    assert not stripe.cancel.called
    assert (await mirror_of(session, subscriber)).paid_until == PERIOD_END


@pytest.mark.parametrize("event", [refunded(), disputed()], ids=["full refund", "dispute"])
async def test_an_older_charge_changes_nothing(client, session, stripe, subscriber, event):
    stripe.charge.update(refunded=True, payment_intent="pi_last_month")

    assert (await deliver(client, event)).status_code == 200

    assert not stripe.cancel.called
    assert (await mirror_of(session, subscriber)).paid_until == PERIOD_END


async def test_a_refund_counts_when_a_zero_invoice_came_after_the_charge(
    client, session, stripe, subscriber
):
    """A switch from annual to monthly leaves a credit, and the invoices it covers take no
    money: the annual charge is still the latest."""
    stripe.charge["refunded"] = True
    stripe.paid_invoices.insert(
        0,
        stripe_object("invoice", id="in_2", amount_paid=0, payments={"object": "list", "data": []}),
    )

    await deliver(client, refunded())

    assert stripe.cancel.call_count == 1


async def test_a_refund_of_an_ended_subscription_cancels_nothing(
    client, session, stripe, subscriber
):
    """Stripe refuses to cancel one twice, and account deletion refunds after it cancels."""
    stripe.subscription["status"] = "canceled"
    stripe.charge["refunded"] = True

    assert (await deliver(client, refunded())).status_code == 200

    assert not stripe.cancel.called
    assert (await mirror_of(session, subscriber)).status == "canceled"


async def test_a_paid_side_that_ends_leaves_a_longer_comp(client, session, stripe, subscriber):
    comp_until = PERIOD_END + timedelta(days=300)
    await mirror_of(session, subscriber)
    subscriber.comp_until = subscriber.entitled_until = comp_until
    await session.commit()
    stripe.charge["refunded"] = True

    await deliver(client, refunded())

    mirror = await mirror_of(session, subscriber)
    assert mirror.paid_until is not None and mirror.paid_until < comp_until
    assert subscriber.entitled_until == comp_until


# --- delivery: replays, order, failures -----------------------------------------


async def test_a_replayed_event_changes_nothing(client, session, stripe, subscriber):
    await deliver(client, subscription_event())
    stripe.subscription["status"] = "canceled"

    r = await deliver(client, subscription_event())

    assert r.status_code == 200
    assert stripe.retrieve.call_count == 1
    assert (await mirror_of(session, subscriber)).status == "active"
    assert await handled(session) == ["evt_customer.subscription.updated"]


def _state(mirror: Subscription, user: User) -> dict[str, object]:
    return {
        "entitled_until": user.entitled_until,
        **{
            name: getattr(mirror, name)
            for name in (
                "status",
                "plan",
                "current_period_end",
                "cancel_at_period_end",
                "trial_end",
                "past_due_since",
                "paid_until",
            )
        },
    }


@pytest.mark.parametrize(
    ("status", "events"),
    [
        pytest.param(
            "past_due", [payment_failed(), subscription_event(at=FAILED_AT)], id="renewal fails"
        ),
        pytest.param(
            "past_due",
            [
                payment_failed(id="evt_first"),
                payment_failed(attempt=2, id="evt_retry", at=FAILED_AT + timedelta(days=3)),
            ],
            id="a retry fails too",
        ),
        pytest.param("active", [payment_failed(), invoice_paid()], id="a retry succeeds"),
    ],
)
async def test_events_in_reverse_order_end_in_the_same_state(
    client, session, stripe, subscriber, status, events
):
    """Both runs start from the same row and hear the same two events. Stripe has already
    reached its final state when the first is handled, which is how late delivery looks."""
    stripe.subscription["status"] = status
    ends = []
    for run, ordered in enumerate((events, events[::-1])):
        mirror = await mirror_of(session, subscriber)
        mirror.status, mirror.past_due_since, mirror.paid_until = "active", None, PERIOD_START
        subscriber.entitled_until = PERIOD_START
        await session.commit()
        for event in ordered:
            r = await deliver(client, {**event, "id": f"{event['id']}_{run}"})
            assert r.status_code == 200
        ends.append(_state(await mirror_of(session, subscriber), subscriber))

    assert ends[0] == ends[1]
    assert ends[0]["status"] == status


async def test_an_end_heard_before_an_earlier_update_stands(client, session, stripe, subscriber):
    """The update's payload says the subscription is active, and it arrives last."""
    stripe.subscription["status"] = "canceled"
    await deliver(client, subscription_event("deleted"))
    ended = _state(await mirror_of(session, subscriber), subscriber)

    await deliver(client, subscription_event("updated"))

    assert _state(await mirror_of(session, subscriber), subscriber) == ended
    assert ended["status"] == "canceled"


async def test_a_failure_answers_500_and_the_retry_is_handled(client, session, stripe, subscriber):
    stripe.renewal_failed()
    works = stripe.retrieve.side_effect
    stripe.retrieve.side_effect = httpx.ConnectError("no route")

    r = await deliver(client, payment_failed())

    assert r.status_code == 500
    assert await handled(session) == []
    assert (await mirror_of(session, subscriber)).status == "active"

    stripe.retrieve.side_effect = works
    assert (await deliver(client, payment_failed())).status_code == 200
    assert (await mirror_of(session, subscriber)).status == "past_due"


async def test_the_account_is_locked_before_stripe_is_read(
    client, session, session_factory, stripe, subscriber
):
    """Otherwise, of two events handled at once, the one that read first could write last."""
    locked: list[bool] = []

    async def read_while_another_tries(_: httpx.Request) -> httpx.Response:
        async with session_factory() as other:
            try:
                await other.execute(
                    select(User.id)
                    .where(User.id == subscriber.id)
                    .with_for_update(nowait=True, key_share=True)
                )
            except DBAPIError:
                locked.append(True)
            else:
                locked.append(False)
        return httpx.Response(200, json=stripe.subscription)

    stripe.retrieve.side_effect = read_while_another_tries

    assert (await deliver(client, subscription_event())).status_code == 200
    assert locked == [True]


# --- what is refused or ignored -------------------------------------------------


@pytest.mark.parametrize("signature", [None, "nonsense"])
async def test_a_bad_signature_is_a_400_and_writes_nothing(
    client, session, stripe, subscriber, signature
):
    stripe.subscription["status"] = "canceled"

    r = await client.post(
        "/billing/webhook",
        content=json.dumps(subscription_event("deleted")),
        headers={"Stripe-Signature": signature} if signature else {},
    )

    assert (r.status_code, r.json()) == (400, {"detail": "invalid_signature"})
    assert not stripe.retrieve.called
    assert await handled(session) == []
    assert (await mirror_of(session, subscriber)).status == "active"


async def test_a_signature_from_another_secret_is_a_400(client, session, stripe):
    r = await deliver(client, subscription_event(), secret="someone-else")

    assert r.status_code == 400
    assert await handled(session) == []


@pytest.mark.parametrize(
    "event",
    [subscription_event("created"), invoice_paid(), refunded()],
    ids=["subscription", "invoice", "charge"],
)
async def test_a_subscription_no_account_has_is_ignored(client, session, stripe, event):
    stripe.charge["refunded"] = True

    assert (await deliver(client, event)).status_code == 200

    assert not stripe.cancel.called
    assert await session.scalar(select(Subscription.id)) is None


async def test_an_invoice_of_no_subscription_is_ignored(client, session, stripe, subscriber):
    event = an_event("invoice.paid", stripe_object("invoice", parent=None))

    assert (await deliver(client, event)).status_code == 200
    assert not stripe.retrieve.called


async def test_an_event_nothing_here_reads_is_a_200(client, session, stripe, subscriber):
    r = await deliver(client, an_event("customer.created", {"id": "cus_1", "object": "customer"}))

    assert r.status_code == 200
    assert not stripe.retrieve.called
    assert await handled(session) == []


async def test_without_a_stripe_key_the_webhook_is_a_503(client):
    """Every deployment until launch. Not a 500: anyone can post here, and each would be an
    error report."""
    app.state.stripe = None

    r = await deliver(client, subscription_event())

    assert (r.status_code, r.json()) == (503, {"detail": "billing_unconfigured"})


async def test_without_a_webhook_secret_the_webhook_is_a_503(client):
    settings = get_settings().model_copy(
        update={
            "stripe_secret_key": SecretStr("stripe-key-under-test"),
            "stripe_webhook_secret": None,
        }
    )
    async with StripeGateway(settings) as gateway:
        app.state.stripe = gateway
        r = await deliver(client, subscription_event())

    assert (r.status_code, r.json()) == (503, {"detail": "billing_unconfigured"})
