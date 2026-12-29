"""What `DELETE /me` does to a subscription (NEU-3412, SB-13): cancelled at once, with the unused
part of the paid period refunded, or the request refused with nothing changed. Stripe is a set
of objects served over respx through the real gateway."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from tests.fixtures.stripe import PERIOD_END, stripe_object, ts
from tests.fixtures.stripe.webhook import STRIPE_API, an_event, deliver
from tests.fixtures.users import _build_authed_client
from upmovies.app.models import User
from upmovies.billing.models import Subscription
from upmovies.main import app

PASSWORD = "hunter2hunter2"
UNAVAILABLE = httpx.Response(500, json={"error": {"type": "api_error", "message": "down"}})


class Stripe:
    """What Stripe holds, and what it was asked to change, in order."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.subscription = stripe_object("subscription", latest_invoice=stripe_object("invoice"))
        self.paid_invoices = [stripe_object("invoice")]
        # What cancelling with proration leaves: $2.67 of the $4 month was not used.
        self.final_invoice = stripe_object(
            "invoice", id="in_final", total=-267, amount_paid=0, starting_balance=0
        )
        self.refunds: list[dict[str, Any]] = []
        self.changes: list[str] = []
        self.retrieve = router.get("/subscriptions/sub_1").mock(
            side_effect=lambda _: httpx.Response(200, json=self.subscription)
        )
        self.cancel = router.delete("/subscriptions/sub_1").mock(side_effect=self._cancel)
        router.get("/invoices").mock(
            side_effect=lambda _: httpx.Response(200, json=_list(self.paid_invoices))
        )
        router.get("/refunds").mock(
            side_effect=lambda request: httpx.Response(
                200,
                json=_list(
                    [
                        refund
                        for refund in self.refunds
                        if refund["payment_intent"] == request.url.params["payment_intent"]
                    ]
                ),
            )
        )
        self.refund = router.post("/refunds").mock(side_effect=self._refund)

    def _cancel(self, request: httpx.Request) -> httpx.Response:
        assert self.subscription["status"] != "canceled", "Stripe refuses a second cancel"
        params = request.url.params
        self.changes.append(f"cancel prorate={params['prorate']}")
        self.subscription["status"] = "canceled"
        self.subscription["cancellation_details"]["comment"] = params.get(
            "cancellation_details[comment]"
        )
        if params["prorate"] == "true":
            self.subscription["latest_invoice"] = self.final_invoice
        return httpx.Response(200, json=self.subscription)

    def _refund(self, request: httpx.Request) -> httpx.Response:
        fields = dict(parse_qsl(request.content.decode()))
        self.changes.append(f"refund {fields['amount']} of {fields['payment_intent']}")
        refund = {
            "id": f"re_{len(self.refunds)}",
            "object": "refund",
            "status": "succeeded",
            "amount": int(fields["amount"]),
            "payment_intent": fields["payment_intent"],
            "metadata": {
                key.removeprefix("metadata[").removesuffix("]"): value
                for key, value in fields.items()
                if key.startswith("metadata[")
            },
        }
        self.refunds.append(refund)
        return httpx.Response(200, json=refund)


def _list(data: list[dict[str, Any]]) -> dict[str, Any]:
    return {"object": "list", "data": data, "has_more": False}


def _paid_invoice(payment_intent: str, amount: int) -> dict[str, Any]:
    invoice = stripe_object("invoice", id=f"in_{payment_intent}", amount_paid=amount)
    payment = invoice["payments"]["data"][0]
    payment["amount_paid"] = amount
    payment["payment"]["payment_intent"] = payment_intent
    return invoice


@pytest.fixture
def stripe() -> Iterator[Stripe]:
    with respx.mock(base_url=STRIPE_API, assert_all_called=False) as router:
        yield Stripe(router)


@pytest.fixture
async def subscriber(session, make_user, make_subscription) -> User:
    """An account whose subscription is `sub_1`, paid to the end of its period."""
    user = await make_user(email="subscriber@example.com", password=PASSWORD)
    mirror = await make_subscription(user, paid_until=PERIOD_END)
    mirror.stripe_subscription_id, mirror.stripe_customer_id = "sub_1", "cus_1"
    user.entitled_until = PERIOD_END
    await session.commit()
    return user


async def delete_account(session, user: User) -> httpx.Response:
    """Ask, on a session of its own: a deletion that works ends them all."""
    async with await _build_authed_client(session, user) as c:
        return await c.request("DELETE", "/me", json={"password": PASSWORD})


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


# --- a live subscription --------------------------------------------------------


async def test_deleting_with_a_paid_subscription_cancels_it_and_refunds_the_unused_part(
    stripe_webhook_client, session, stripe, subscriber, mailbox
):
    r = await delete_account(session, subscriber)

    assert r.status_code == 200
    assert stripe.changes == ["cancel prorate=true", "refund 267 of pi_1"]
    mirror = await mirror_of(session, subscriber)
    assert subscriber.purge_after is not None
    assert mirror.status == "canceled"
    assert mirror.paid_until is not None and mirror.paid_until <= datetime.now(UTC)
    assert subscriber.entitled_until == mirror.paid_until
    [mail] = mailbox.sent
    for part in (mail.text, mail.html):
        assert "cancelled your subscription" in part
        assert "$2.67" in part


async def test_deleting_during_the_trial_cancels_and_refunds_nothing(
    stripe_webhook_client, session, stripe, subscriber, mailbox
):
    stripe.subscription.update(status="trialing", trial_end=ts(PERIOD_END))
    stripe.subscription["latest_invoice"].update(amount_paid=0, total=0)
    stripe.paid_invoices = []

    r = await delete_account(session, subscriber)

    assert r.status_code == 200
    assert stripe.changes == ["cancel prorate=false"]
    mirror = await mirror_of(session, subscriber)
    assert subscriber.purge_after is not None
    assert mirror.paid_until is not None and mirror.paid_until <= datetime.now(UTC)
    [mail] = mailbox.sent
    assert "cancelled your subscription" in mail.text
    assert "refunded" not in mail.text


@pytest.mark.parametrize(
    ("status", "invoice_status"),
    [
        pytest.param("past_due", "open", id="the renewal's charge failed"),
        # For about an hour after a renewal Stripe has not charged it yet.
        pytest.param("active", "draft", id="the renewal is not charged yet"),
    ],
)
async def test_a_period_that_was_never_paid_for_is_not_refunded(
    stripe_webhook_client, session, stripe, subscriber, status, invoice_status
):
    """Stripe's proration credits it all the same, and the last payment was for the period
    before, which was used."""
    stripe.subscription["status"] = status
    stripe.subscription["latest_invoice"].update(status=invoice_status, amount_paid=0)

    assert (await delete_account(session, subscriber)).status_code == 200

    assert stripe.changes == ["cancel prorate=false"]


async def test_credit_left_by_a_plan_switch_is_refunded_too(
    stripe_webhook_client, session, stripe, subscriber
):
    """Annual to monthly: the $40 paid for months the account will not have."""
    stripe.paid_invoices = [_paid_invoice("pi_annual", 4000)]
    stripe.final_invoice.update(total=-200, starting_balance=-3000)

    await delete_account(session, subscriber)

    assert stripe.changes[1:] == ["refund 3200 of pi_annual"]


async def test_a_refund_larger_than_the_latest_payment_takes_the_rest_from_the_one_before(
    stripe_webhook_client, session, stripe, subscriber
):
    """Monthly to annual: the unused month paid part of the year. Stripe refuses a refund of
    more than is left of a payment, and part of this one was already given back by hand."""
    stripe.paid_invoices = [_paid_invoice("pi_annual", 3700), _paid_invoice("pi_monthly", 400)]
    stripe.final_invoice["total"] = -3900
    stripe.refunds = [
        {
            "id": f"re_{status}",
            "object": "refund",
            "status": status,
            "amount": amount,
            "payment_intent": "pi_annual",
            "metadata": {},
        }
        for status, amount in (("succeeded", 100), ("failed", 500))
    ]

    await delete_account(session, subscriber)

    assert stripe.changes[1:] == ["refund 3600 of pi_annual", "refund 300 of pi_monthly"]


# --- Stripe fails ---------------------------------------------------------------


async def test_a_cancel_that_fails_is_a_502_and_changes_nothing(
    stripe_webhook_client, session, stripe, subscriber, mailbox
):
    stripe.cancel.side_effect = lambda _: UNAVAILABLE

    r = await delete_account(session, subscriber)

    assert (r.status_code, r.json()) == (502, {"detail": "stripe_unavailable"})
    mirror = await mirror_of(session, subscriber)
    assert subscriber.purge_after is None
    assert (mirror.status, mirror.paid_until) == ("active", PERIOD_END)
    assert mailbox.sent == []


@pytest.mark.parametrize("webhook_first", [False, True], ids=["at once", "after the webhook"])
async def test_a_refund_that_failed_is_made_when_the_owner_asks_again(
    stripe_webhook_client, session, stripe, subscriber, mailbox, webhook_first
):
    """The cancellation stands, so by then the mirror may already say the subscription ended."""
    works = stripe.refund.side_effect
    stripe.refund.side_effect = lambda _: UNAVAILABLE

    assert (await delete_account(session, subscriber)).status_code == 502
    await mirror_of(session, subscriber)
    assert subscriber.purge_after is None
    if webhook_first:
        event = an_event("customer.subscription.deleted", stripe_object("subscription"))
        assert (await deliver(stripe_webhook_client, event)).status_code == 200
        assert (await mirror_of(session, subscriber)).status == "canceled"

    stripe.refund.side_effect = works
    assert (await delete_account(session, subscriber)).status_code == 200

    assert stripe.changes == ["cancel prorate=true", "refund 267 of pi_1"]
    await mirror_of(session, subscriber)
    assert subscriber.purge_after is not None
    [mail] = mailbox.sent
    assert "$2.67" in mail.text


async def test_without_a_stripe_key_a_subscriber_cannot_delete(session, subscriber):
    r = await delete_account(session, subscriber)

    assert (r.status_code, r.json()) == (503, {"detail": "billing_unconfigured"})
    await mirror_of(session, subscriber)
    assert subscriber.purge_after is None


# --- nothing to end -------------------------------------------------------------


async def test_a_subscription_that_ended_by_itself_is_not_refunded_or_mentioned(
    stripe_webhook_client, session, stripe, subscriber, mailbox
):
    mirror = await mirror_of(session, subscriber)
    mirror.status = stripe.subscription["status"] = "canceled"
    mirror.paid_until = subscriber.entitled_until = datetime.now(UTC) - timedelta(days=1)
    await session.commit()

    assert (await delete_account(session, subscriber)).status_code == 200

    assert stripe.changes == []
    [mail] = mailbox.sent
    assert "subscription" not in mail.text


@pytest.mark.parametrize(("status", "answer"), [("canceled", 200), ("active", 502)])
async def test_a_subscription_stripe_does_not_have_blocks_only_a_live_one(
    stripe_webhook_client, session, stripe, subscriber, status, answer
):
    """For a live one it means the key is wrong, and the real one would go on being charged."""
    mirror = await mirror_of(session, subscriber)
    mirror.status = status
    await session.commit()
    stripe.retrieve.side_effect = lambda _: httpx.Response(
        404, json={"error": {"type": "invalid_request_error", "code": "resource_missing"}}
    )

    assert (await delete_account(session, subscriber)).status_code == answer


async def test_the_wrong_password_reaches_nothing_in_stripe(
    stripe_webhook_client, session, stripe, subscriber
):
    async with await _build_authed_client(session, subscriber) as c:
        r = await c.request("DELETE", "/me", json={"password": "wrong"})

    assert r.status_code == 401
    assert not stripe.retrieve.called


# --- after a restore ------------------------------------------------------------


async def test_a_restored_account_has_no_subscription_and_a_second_deletion_refunds_nothing_more(
    stripe_webhook_client, session, stripe, subscriber, mailbox
):
    await delete_account(session, subscriber)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        r = await c.post("/auth/restore", json={"email": subscriber.email, "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert (body["entitled"], body["subscription"]["status"]) == (False, "canceled")

    assert (await delete_account(session, subscriber)).status_code == 200

    assert stripe.changes == ["cancel prorate=true", "refund 267 of pi_1"]
    assert "subscription" not in mailbox.sent[-1].text
