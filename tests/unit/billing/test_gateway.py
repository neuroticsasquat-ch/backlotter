"""`StripeGateway`: what each call puts on the wire, what a failure looks like to the caller,
and the boot check that refuses to sell without the settings selling needs."""

import json
import time
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from pydantic import SecretStr
from sentry_sdk.utils import event_from_exception
from stripe import WebhookSignature

from tests.fixtures.stripe import stripe_object
from upmovies.billing.gateway import (
    BillingConfigurationError,
    Payment,
    SignatureVerificationError,
    StripeError,
    StripeGateway,
    validate_billing_configuration,
)
from upmovies.config import Settings, get_settings
from upmovies.telemetry import event_scrubber

STRIPE_API = "https://api.stripe.com/v1"

BILLING_CONFIG: dict[str, object] = {
    "billing_enabled": True,
    "stripe_secret_key": SecretStr("stripe-key-under-test"),
    "stripe_webhook_secret": SecretStr("webhook-secret-under-test"),
    "stripe_price_monthly": "price_monthly",
    "stripe_price_annual": "price_annual",
    "support_email": "Backlotter <support@example.com>",
}

NO_BILLING: dict[str, object] = {
    "billing_enabled": False,
    "stripe_secret_key": None,
    "stripe_webhook_secret": None,
    "stripe_price_monthly": "",
    "stripe_price_annual": "",
    "support_email": "",
}

SUBSCRIPTION: dict[str, Any] = {
    "id": "sub_1",
    "object": "subscription",
    "status": "active",
    "customer": "cus_1",
    "items": {
        "object": "list",
        "data": [
            {
                "id": "si_1",
                "object": "subscription_item",
                "current_period_end": 1_800_000_000,
                "price": {"id": "price_monthly", "object": "price"},
            }
        ],
    },
}


def settings_with(**overrides: object) -> Settings:
    return get_settings().model_copy(update=overrides)


@pytest.fixture
async def gateway() -> AsyncIterator[StripeGateway]:
    async with StripeGateway(settings_with(**BILLING_CONFIG)) as gateway:
        yield gateway


def sent(route: respx.Route) -> dict[str, str]:
    """The one request `route` got, as the form fields it carried (Stripe's v1 bodies are
    form-encoded, nested keys as `a[b]`)."""
    assert route.call_count == 1
    return _fields(route.calls.last.request.content.decode())


def sent_query(route: respx.Route) -> dict[str, str]:
    assert route.call_count == 1
    return _fields(route.calls.last.request.url.query.decode())


def _fields(encoded: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(encoded).items()}


# --- Checkout and the portal ----------------------------------------------------


TERMS = "**It renews.** I agree to the [Terms](https://app.test/terms)."
CHECKOUT_FIELDS = {
    "mode": "subscription",
    "consent_collection[terms_of_service]": "required",
    "custom_text[terms_of_service_acceptance][message]": TERMS,
    "line_items[0][quantity]": "1",
    "billing_address_collection": "required",
    "automatic_tax[enabled]": "true",
    "success_url": "https://app.test/subscribe/done",
    "cancel_url": "https://app.test/subscribe",
    "client_reference_id": "user-1",
    "customer_email": "ada@example.com",
}


@respx.mock
@pytest.mark.parametrize(
    ("plan", "price"), [("monthly", "price_monthly"), ("annual", "price_annual")]
)
async def test_a_checkout_session_sells_the_plans_price_to_the_account(gateway, plan, price):
    route = respx.post(f"{STRIPE_API}/checkout/sessions").respond(
        json={"id": "cs_1", "object": "checkout.session", "url": "https://checkout.test/cs_1"}
    )

    url = await gateway.create_checkout_session(
        plan=plan,
        terms_acceptance=TERMS,
        success_url="https://app.test/subscribe/done",
        cancel_url="https://app.test/subscribe",
        client_reference_id="user-1",
        customer_email="ada@example.com",
    )

    assert url == "https://checkout.test/cs_1"
    # Whole-body equality: no trial unless the caller asked for one.
    assert sent(route) == {**CHECKOUT_FIELDS, "line_items[0][price]": price}
    assert route.calls.last.request.headers["Authorization"] == "Bearer stripe-key-under-test"


@respx.mock
async def test_a_checkout_session_carries_the_trial(gateway):
    route = respx.post(f"{STRIPE_API}/checkout/sessions").respond(
        json={"id": "cs_1", "object": "checkout.session", "url": "https://checkout.test/cs_1"}
    )

    await gateway.create_checkout_session(
        plan="monthly",
        terms_acceptance=TERMS,
        success_url="https://app.test/subscribe/done",
        cancel_url="https://app.test/subscribe",
        client_reference_id="user-1",
        customer_email="ada@example.com",
        trial_days=14,
    )

    assert sent(route) == {
        **CHECKOUT_FIELDS,
        "line_items[0][price]": "price_monthly",
        "subscription_data[trial_period_days]": "14",
    }


async def test_a_plan_without_a_price_is_refused_before_stripe_is_called():
    async with StripeGateway(
        settings_with(**{**BILLING_CONFIG, "stripe_price_annual": ""})
    ) as gateway:
        with pytest.raises(BillingConfigurationError, match="STRIPE_PRICE_ANNUAL"):
            await gateway.create_checkout_session(
                plan="annual",
                terms_acceptance=TERMS,
                success_url="https://app.test/a",
                cancel_url="https://app.test/b",
                client_reference_id="user-1",
                customer_email="ada@example.com",
            )


@respx.mock
async def test_a_portal_session_answers_its_url(gateway):
    route = respx.post(f"{STRIPE_API}/billing_portal/sessions").respond(
        json={"id": "bps_1", "object": "billing_portal.session", "url": "https://portal.test/1"}
    )

    url = await gateway.create_portal_session(
        customer_id="cus_1", return_url="https://app.test/settings"
    )

    assert url == "https://portal.test/1"
    assert sent(route) == {"customer": "cus_1", "return_url": "https://app.test/settings"}


# --- subscriptions, refunds, customers ------------------------------------------


@respx.mock
async def test_retrieving_a_subscription_brings_its_latest_payment(gateway):
    route = respx.get(f"{STRIPE_API}/subscriptions/sub_1").respond(json=SUBSCRIPTION)

    subscription = await gateway.retrieve_subscription("sub_1")

    assert subscription.status == "active"
    assert subscription["items"].data[0].current_period_end == 1_800_000_000
    assert sent_query(route) == {"expand[0]": "latest_invoice.payments"}


@respx.mock
async def test_retrieving_a_charge(gateway):
    respx.get(f"{STRIPE_API}/charges/ch_1").respond(json=stripe_object("charge", refunded=True))

    charge = await gateway.retrieve_charge("ch_1")

    assert (charge.refunded, charge.payment_intent) == (True, "pi_1")


def paid_invoices(*invoices: dict[str, Any]) -> respx.Route:
    return respx.get(f"{STRIPE_API}/invoices").respond(
        json={"object": "list", "data": list(invoices), "has_more": False}
    )


def paid_invoice(id: str, *, payment_intent: str, amount: int) -> dict[str, Any]:
    invoice = stripe_object("invoice", id=id, amount_paid=amount)
    payment = invoice["payments"]["data"][0]
    payment["amount_paid"], payment["payment"]["payment_intent"] = amount, payment_intent
    return invoice


@respx.mock
async def test_the_payments_are_those_that_took_money_newest_first(gateway):
    paid_invoices(
        stripe_object("invoice", id="in_3", amount_paid=0),
        paid_invoice("in_2", payment_intent="pi_2", amount=3700),
        stripe_object("invoice", id="in_1"),
    )

    assert await gateway.list_payments("sub_1") == [Payment("pi_2", 3700), Payment("pi_1", 400)]


@respx.mock
async def test_the_latest_payment_is_the_newest_that_took_money(gateway):
    marked_paid_by_hand = stripe_object("invoice", id="in_4")
    marked_paid_by_hand["payments"]["data"][0]["payment"] = {
        "type": "payment_record",
        "payment_record": "pr_1",
    }
    route = paid_invoices(
        marked_paid_by_hand,
        stripe_object("invoice", id="in_3", amount_paid=0),
        paid_invoice("in_2", payment_intent="pi_2", amount=3700),
        stripe_object("invoice", id="in_1"),
        stripe_object("invoice", id="in_0", payments=None),
    )

    assert await gateway.latest_payment_intent_id("sub_1") == "pi_2"
    assert sent_query(route) == {
        "subscription": "sub_1",
        "status": "paid",
        "limit": "100",
        "expand[0]": "data.payments",
    }


@respx.mock
async def test_a_trial_has_no_latest_payment(gateway):
    paid_invoices(stripe_object("invoice", amount_paid=0))

    assert await gateway.latest_payment_intent_id("sub_1") is None


@respx.mock
@pytest.mark.parametrize(("prorate", "flag"), [(True, "true"), (False, "false")])
async def test_cancelling_ends_the_subscription_now(gateway, prorate, flag):
    """Proration and the final invoice go together: a credit left pending on a cancelled
    subscription is one nothing would ever settle."""
    route = respx.delete(f"{STRIPE_API}/subscriptions/sub_1").respond(
        json={**SUBSCRIPTION, "status": "canceled"}
    )

    subscription = await gateway.cancel_subscription("sub_1", prorate=prorate)

    assert subscription.status == "canceled"
    assert sent_query(route) == {
        "prorate": flag,
        "invoice_now": flag,
        "expand[0]": "latest_invoice.payments",
    }


@respx.mock
@pytest.mark.parametrize(("amount", "extra"), [(None, {}), (250, {"amount": "250"})])
async def test_a_refund_is_of_the_whole_payment_or_of_an_amount(gateway, amount, extra):
    route = respx.post(f"{STRIPE_API}/refunds").respond(
        json={"id": "re_1", "object": "refund", "status": "succeeded"}
    )

    refund = await gateway.refund(
        payment_intent_id="pi_1", amount=amount, idempotency_key="delete-user-1"
    )

    assert refund.id == "re_1"
    assert sent(route) == {"payment_intent": "pi_1", **extra}
    assert route.calls.last.request.headers["Idempotency-Key"] == "delete-user-1"


@respx.mock
async def test_a_refund_can_be_marked_and_leave_its_key_to_the_sdk(gateway):
    route = respx.post(f"{STRIPE_API}/refunds").respond(json={"id": "re_1", "object": "refund"})

    await gateway.refund(payment_intent_id="pi_1", metadata={"account_deletion": "sub_1"})

    assert sent(route) == {"payment_intent": "pi_1", "metadata[account_deletion]": "sub_1"}
    assert route.calls.last.request.headers["Idempotency-Key"]


@respx.mock
async def test_listing_the_refunds_of_a_payment(gateway):
    route = respx.get(f"{STRIPE_API}/refunds").respond(
        json={
            "object": "list",
            "data": [{"id": "re_1", "object": "refund", "amount": 250, "status": "failed"}],
            "has_more": False,
        }
    )

    [refund] = await gateway.list_refunds("pi_1")

    assert (refund.amount, refund.status) == (250, "failed")
    assert sent_query(route) == {"payment_intent": "pi_1", "limit": "100"}


@respx.mock
async def test_a_cancellation_can_carry_a_comment(gateway):
    route = respx.delete(f"{STRIPE_API}/subscriptions/sub_1").respond(json=SUBSCRIPTION)

    await gateway.cancel_subscription("sub_1", prorate=False, comment="why")

    assert sent_query(route)["cancellation_details[comment]"] == "why"


@respx.mock
async def test_deleting_a_customer(gateway):
    route = respx.delete(f"{STRIPE_API}/customers/cus_1").respond(
        json={"id": "cus_1", "object": "customer", "deleted": True}
    )

    await gateway.delete_customer("cus_1")

    assert route.call_count == 1


# --- failures -------------------------------------------------------------------


@respx.mock
async def test_a_refusal_is_a_stripe_error_naming_its_code(gateway):
    respx.delete(f"{STRIPE_API}/customers/cus_gone").respond(
        404, json={"error": {"type": "invalid_request_error", "code": "resource_missing"}}
    )

    with pytest.raises(StripeError) as caught:
        await gateway.delete_customer("cus_gone")

    assert caught.value.http_status == 404
    assert caught.value.code == "resource_missing"


@respx.mock
@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": httpx.ConnectError("no route")},
        {"return_value": httpx.Response(400, json={"error": {"message": "no"}})},
    ],
    ids=["unreachable", "refused"],
)
async def test_a_reported_failure_does_not_carry_the_key(monkeypatch, failure):
    """The SDK's frames hold the `Authorization` header in a plain dict, which the scrubber
    does not look inside, so an outage reported with them would send Bugsink the live key
    (NEU-3008)."""
    monkeypatch.setattr("upmovies.billing.gateway.MAX_NETWORK_RETRIES", 0)
    respx.get(f"{STRIPE_API}/subscriptions/sub_1").mock(**failure)

    async with StripeGateway(settings_with(**BILLING_CONFIG)) as gateway:
        with pytest.raises(StripeError) as caught:
            await gateway.retrieve_subscription("sub_1")

    event, _ = event_from_exception(
        caught.value,
        client_options={
            "include_local_variables": True,
            "include_source_context": False,
            "max_value_length": 10_000,
        },
    )
    event_scrubber().scrub_event(event)
    assert "retrieve_subscription" in json.dumps(event, default=repr)
    assert "stripe-key-under-test" not in json.dumps(event, default=repr)


# --- the webhook signature ------------------------------------------------------


EVENT = json.dumps(
    {"id": "evt_1", "object": "event", "type": "invoice.paid", "data": {"object": {}}}
)


def signature_for(payload: str, *, secret: str = "webhook-secret-under-test", age: int = 0) -> str:
    return WebhookSignature.generate_signature_header(
        payload, secret, timestamp=int(time.time()) - age
    )


async def test_a_signed_webhook_body_is_its_event(gateway):
    event = gateway.verify_webhook(EVENT.encode(), signature_for(EVENT))

    assert event.id == "evt_1"
    assert event.type == "invoice.paid"


@pytest.mark.parametrize(
    ("payload", "signature"),
    [
        (EVENT.encode(), None),
        (EVENT.encode(), "nonsense"),
        (EVENT.encode(), signature_for(EVENT, secret="someone-else")),
        (EVENT.encode().replace(b"evt_1", b"evt_2"), signature_for(EVENT)),
        (EVENT.encode(), signature_for(EVENT, age=3600)),
        (b"\xff\xfe", signature_for(EVENT)),
        (EVENT.encode(), signature_for(EVENT) + "\xe9"),
    ],
    ids=["missing", "malformed", "wrong-secret", "altered", "stale", "not-utf8", "not-ascii"],
)
async def test_a_body_stripe_did_not_sign_is_refused(gateway, payload, signature):
    """The last two are what any caller can send to a public route, and the SDK answers them
    with a `UnicodeDecodeError` and a `TypeError`: a 500 where a 400 is owed."""
    with pytest.raises(SignatureVerificationError):
        gateway.verify_webhook(payload, signature)


async def test_a_webhook_cannot_be_verified_without_its_secret():
    """A fault of ours and not of the sender, so it is not a bad signature: answered as one,
    Stripe's events would be refused as forgeries."""
    async with StripeGateway(
        settings_with(**{**BILLING_CONFIG, "stripe_webhook_secret": SecretStr("")})
    ) as gateway:
        with pytest.raises(BillingConfigurationError, match="STRIPE_WEBHOOK_SECRET"):
            gateway.verify_webhook(EVENT.encode(), signature_for(EVENT))


# --- construction and the boot check --------------------------------------------


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_a_gateway_needs_a_key(key):
    with pytest.raises(BillingConfigurationError, match="STRIPE_SECRET_KEY"):
        StripeGateway(settings_with(**{**BILLING_CONFIG, "stripe_secret_key": key}))


async def test_a_gateway_does_not_need_billing_to_be_on():
    """SB-16: the webhook endpoint works either way, so an existing subscription still ends
    while selling is off."""
    async with StripeGateway(settings_with(**{**BILLING_CONFIG, "billing_enabled": False})) as off:
        assert off.verify_webhook(EVENT.encode(), signature_for(EVENT)).id == "evt_1"


def test_billing_off_boots_with_nothing_set():
    validate_billing_configuration(settings_with(**NO_BILLING))


def test_billing_on_boots_with_everything_set():
    validate_billing_configuration(settings_with(**BILLING_CONFIG))


@pytest.mark.parametrize(
    ("field", "empty"),
    [
        ("stripe_secret_key", SecretStr("")),
        ("stripe_secret_key", None),
        ("stripe_webhook_secret", SecretStr("")),
        ("stripe_webhook_secret", None),
        ("stripe_price_monthly", ""),
        ("stripe_price_annual", ""),
        ("support_email", ""),
    ],
)
def test_billing_on_refuses_to_boot_with_a_setting_empty(field, empty):
    with pytest.raises(BillingConfigurationError) as caught:
        validate_billing_configuration(settings_with(**{**BILLING_CONFIG, field: empty}))

    named = [name for name in BILLING_CONFIG if name.upper() in str(caught.value)]
    assert named == ["billing_enabled", field]


def test_every_empty_setting_is_named_by_one_failed_boot():
    with pytest.raises(BillingConfigurationError) as caught:
        validate_billing_configuration(settings_with(**{**NO_BILLING, "billing_enabled": True}))

    assert all(name.upper() in str(caught.value) for name in BILLING_CONFIG)
