"""`POST /billing/checkout` and `POST /me/billing/portal` (NEU-3411): what each asks Stripe for,
and who is refused. Stripe is respx behind the real gateway."""

from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime
from urllib.parse import parse_qsl

import httpx
import pytest
import respx
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.rate_limit import MemoryStore, get_rate_limit_store
from upmovies.billing.gateway import StripeGateway
from upmovies.config import get_settings
from upmovies.db import SessionLocal
from upmovies.deps import get_session
from upmovies.main import app

STRIPE_API = "https://api.stripe.com/v1"
CHECKOUT_URL = "https://checkout.test/cs_1"
PORTAL_URL = "https://portal.test/bps_1"
PAST = datetime(2026, 1, 1, tzinfo=UTC)

# The checkbox's text (NEU-3440), by plan and by whether the session has a trial. Approved wording:
# written out whole, so that no change to it goes unseen.
TERMS_ACCEPTANCE = {
    ("monthly", True): (
        "**I agree that my subscription renews automatically: when the 14-day free trial ends, "
        "and then every month, my card is charged the price shown here, until I cancel.** "
        "I agree to the [Terms of Service](https://site.test/terms) and "
        "[Privacy Policy](https://site.test/privacy)."
    ),
    ("annual", True): (
        "**I agree that my subscription renews automatically: when the 14-day free trial ends, "
        "and then every year, my card is charged the price shown here, until I cancel.** "
        "I agree to the [Terms of Service](https://site.test/terms) and "
        "[Privacy Policy](https://site.test/privacy)."
    ),
    ("monthly", False): (
        "**I agree that my subscription renews automatically: every month my card is charged "
        "the price shown here, until I cancel.** "
        "I agree to the [Terms of Service](https://site.test/terms) and "
        "[Privacy Policy](https://site.test/privacy)."
    ),
    ("annual", False): (
        "**I agree that my subscription renews automatically: every year my card is charged "
        "the price shown here, until I cancel.** "
        "I agree to the [Terms of Service](https://site.test/terms) and "
        "[Privacy Policy](https://site.test/privacy)."
    ),
}
TERMS_FIELD = "custom_text[terms_of_service_acceptance][message]"

# What every first Checkout asks for, besides whose it is.
TRIAL_SESSION = {
    "mode": "subscription",
    "consent_collection[terms_of_service]": "required",
    TERMS_FIELD: TERMS_ACCEPTANCE["monthly", True],
    "line_items[0][price]": "price_monthly",
    "line_items[0][quantity]": "1",
    "billing_address_collection": "required",
    "automatic_tax[enabled]": "true",
    "success_url": "https://site.test/subscribe/done",
    "cancel_url": "https://site.test/subscribe",
    "subscription_data[trial_period_days]": "14",
}


class Stripe:
    def __init__(self, router: respx.MockRouter) -> None:
        self.checkout = router.post("/checkout/sessions").respond(
            json={"id": "cs_1", "object": "checkout.session", "url": CHECKOUT_URL}
        )
        self.portal = router.post("/billing_portal/sessions").respond(
            json={"id": "bps_1", "object": "billing_portal.session", "url": PORTAL_URL}
        )


@pytest.fixture
def stripe() -> Iterator[Stripe]:
    with respx.mock(base_url=STRIPE_API, assert_all_called=False) as router:
        yield Stripe(router)


@pytest.fixture
def use_settings(monkeypatch) -> Callable[..., None]:
    """Billing on sale, plus whatever a test changes."""

    def _use(**changes: object) -> None:
        settings = get_settings().model_copy(
            update={
                "billing_enabled": True,
                "stripe_secret_key": SecretStr("stripe-key-under-test"),
                "stripe_price_monthly": "price_monthly",
                "stripe_price_annual": "price_annual",
                "public_base_url": "https://site.test/",
                **changes,
            }
        )
        monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)

    return _use


@pytest.fixture(autouse=True)
async def on_sale(use_settings, monkeypatch) -> AsyncIterator[None]:
    use_settings()
    monkeypatch.setattr("upmovies.billing.gateway.MAX_NETWORK_RETRIES", 0)
    async with StripeGateway(app.dependency_overrides[get_settings]()) as gateway:
        app.state.stripe = gateway
        yield
    app.state.stripe = None


@pytest.fixture
async def visitor(session) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        yield c


def sent(route: respx.Route) -> dict[str, str]:
    return dict(parse_qsl(route.calls.last.request.content.decode()))


# --- Checkout -------------------------------------------------------------------


async def test_a_first_checkout_is_the_accounts_own_and_has_a_trial(free_client, stripe):
    r = await free_client.post("/billing/checkout", json={"plan": "monthly"})

    assert (r.status_code, r.json()) == (200, {"url": CHECKOUT_URL})
    # The whole body, so nothing else about the account can slip in.
    assert sent(stripe.checkout) == {
        **TRIAL_SESSION,
        "client_reference_id": str(free_client.user.id),
        "customer_email": free_client.user.email,
    }


async def test_a_checkout_needs_a_session_a_verified_address_and_a_csrf_token(
    visitor, authed_client, free_client, stripe
):
    """FT-13. `authed_client`'s address is unverified."""
    plan = {"plan": "monthly"}

    signed_out = await visitor.post("/billing/checkout", json=plan)
    unverified = await authed_client.post("/billing/checkout", json=plan)
    forged = await free_client.post(
        "/billing/checkout", json=plan, headers={"X-CSRF-Token": "wrong"}
    )
    del free_client.headers["X-CSRF-Token"]
    bare = await free_client.post("/billing/checkout", json=plan)

    assert (signed_out.status_code, signed_out.json()["detail"]) == (401, "auth_required")
    assert (unverified.status_code, unverified.json()["detail"]) == (403, "verification_required")
    for refused in (forged, bare):
        assert (refused.status_code, refused.json()["detail"]) == (403, "csrf_invalid")
    assert not stripe.checkout.called


async def test_an_entitled_account_is_asked_to_verify_too(session, entitled_client, stripe):
    entitled_client.user.email_verified_at = None
    await session.commit()

    r = await entitled_client.post("/billing/checkout", json={"plan": "monthly"})

    assert (r.status_code, r.json()) == (403, {"detail": "verification_required"})
    assert not stripe.checkout.called


async def test_the_annual_plan_sells_the_annual_price(free_client, stripe):
    await free_client.post("/billing/checkout", json={"plan": "annual"})

    assert sent(stripe.checkout)["line_items[0][price]"] == "price_annual"


@pytest.mark.parametrize("plan", ["monthly", "annual"])
async def test_a_first_subscriber_agrees_to_a_renewal_after_the_trial(free_client, stripe, plan):
    await free_client.post("/billing/checkout", json={"plan": plan})

    assert sent(stripe.checkout)[TERMS_FIELD] == TERMS_ACCEPTANCE[plan, True]


@pytest.mark.parametrize("plan", ["monthly", "annual"])
async def test_a_returning_subscriber_agrees_to_a_renewal_with_no_trial_in_it(
    free_client, stripe, make_subscription, plan
):
    await make_subscription(free_client.user, paid_until=PAST, status="canceled")

    await free_client.post("/billing/checkout", json={"plan": plan})

    assert sent(stripe.checkout)[TERMS_FIELD] == TERMS_ACCEPTANCE[plan, False]


@pytest.mark.parametrize("status", ["canceled", "incomplete_expired"])
async def test_an_account_whose_subscription_ended_gets_no_second_trial(
    free_client, stripe, make_subscription, status
):
    await make_subscription(free_client.user, paid_until=PAST, status=status)

    r = await free_client.post("/billing/checkout", json={"plan": "monthly"})

    assert r.status_code == 200
    body = sent(stripe.checkout)
    assert body["client_reference_id"] == str(free_client.user.id)
    assert body["customer_email"] == free_client.user.email
    assert not [field for field in body if field.startswith("subscription_data")]


# The last has no access but has not ended in Stripe, so a second would run beside it.
@pytest.mark.parametrize("status", ["trialing", "active", "past_due", "unpaid"])
async def test_an_account_with_a_live_subscription_is_refused(
    free_client, stripe, make_subscription, status
):
    await make_subscription(free_client.user, paid_until=PAST, status=status)

    r = await free_client.post("/billing/checkout", json={"plan": "annual"})

    assert (r.status_code, r.json()) == (409, {"detail": "already_subscribed"})
    assert not stripe.checkout.called


async def test_an_unknown_plan_is_refused(free_client, stripe):
    r = await free_client.post("/billing/checkout", json={"plan": "weekly"})

    assert r.status_code == 422
    assert not stripe.checkout.called


async def test_the_eleventh_checkout_from_one_address_is_refused(
    free_client, stripe, use_settings, monkeypatch
):
    """On the bucket's default size, with the clock stopped."""
    use_settings(rate_limit_enabled=True)
    store = MemoryStore(clock=lambda: 1000.0)
    monkeypatch.setitem(app.dependency_overrides, get_rate_limit_store, lambda: store)

    answers = [
        await free_client.post("/billing/checkout", json={"plan": "monthly"}) for _ in range(11)
    ]

    assert [r.status_code for r in answers] == [200] * 10 + [429]
    assert answers[-1].json()["bucket"] == "checkout"


async def test_no_connection_is_held_while_stripe_answers(free_client, stripe, monkeypatch):
    in_transaction: list[bool] = []

    async def one_session() -> AsyncIterator[AsyncSession]:
        async with SessionLocal() as db:

            def answer(_: httpx.Request) -> httpx.Response:
                in_transaction.append(db.in_transaction())
                return httpx.Response(
                    200, json={"id": "cs_1", "object": "checkout.session", "url": CHECKOUT_URL}
                )

            stripe.checkout.mock(side_effect=answer)
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, one_session)

    r = await free_client.post("/billing/checkout", json={"plan": "monthly"})

    assert r.status_code == 200
    assert in_transaction == [False]


# --- the portal -----------------------------------------------------------------


@pytest.mark.parametrize("status", ["active", "past_due", "canceled"])
async def test_an_account_with_a_customer_reaches_the_portal_without_access(
    authed_client, stripe, make_subscription, status
):
    """`authed_client` is not entitled, which is the account that most needs the portal."""
    subscription = await make_subscription(authed_client.user, paid_until=PAST, status=status)

    r = await authed_client.post("/me/billing/portal")

    assert (r.status_code, r.json()) == (200, {"url": PORTAL_URL})
    assert sent(stripe.portal) == {
        "customer": subscription.stripe_customer_id,
        "return_url": "https://site.test/me/settings",
    }


async def test_a_comped_account_has_no_portal(entitled_client, stripe):
    r = await entitled_client.post("/me/billing/portal")

    assert (r.status_code, r.json()) == (404, {"detail": "no_subscription"})
    assert not stripe.portal.called


async def test_the_portal_needs_a_session_and_a_csrf_token(visitor, authed_client, stripe):
    signed_out = await visitor.post("/me/billing/portal")
    forged = await authed_client.post("/me/billing/portal", headers={"X-CSRF-Token": "wrong"})

    assert (signed_out.status_code, signed_out.json()["detail"]) == (401, "auth_required")
    assert (forged.status_code, forged.json()["detail"]) == (403, "csrf_invalid")
    assert not stripe.portal.called


# --- both -----------------------------------------------------------------------


async def test_both_are_404_while_billing_is_off(
    visitor, authed_client, stripe, use_settings, make_subscription
):
    """With no Stripe key either, as every deployment is until launch."""
    use_settings(billing_enabled=False)
    app.state.stripe = None
    await make_subscription(authed_client.user, paid_until=PAST)

    answers = [
        await visitor.post("/billing/checkout", json={"plan": "monthly"}),
        await authed_client.post("/billing/checkout", json={"plan": "monthly"}),
        await visitor.post("/me/billing/portal"),
        await authed_client.post("/me/billing/portal"),
    ]

    assert [(r.status_code, r.json()) for r in answers] == [
        (404, {"detail": "billing_disabled"})
    ] * 4
    assert not stripe.checkout.called
    assert not stripe.portal.called


async def test_a_failure_at_stripe_is_a_503(free_client, stripe, make_subscription, caplog):
    await make_subscription(free_client.user, paid_until=PAST, status="canceled")
    stripe.checkout.respond(400, json={"error": {"message": "No such price"}})
    stripe.portal.respond(500)

    answers = [
        await free_client.post("/billing/checkout", json={"plan": "monthly"}),
        await free_client.post("/me/billing/portal"),
    ]

    assert [(r.status_code, r.json()) for r in answers] == [
        (503, {"detail": "stripe_unavailable"})
    ] * 2
    # Not errors: the 503 itself is what reaches Bugsink, and an error would be a second event.
    logged = [r.levelname for r in caplog.records if "stripe refused" in r.getMessage()]
    assert logged == ["WARNING"] * 2
