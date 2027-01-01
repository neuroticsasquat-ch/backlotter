"""The test run's helper (NEU-3418, `docs/deploy/billing.md` §4). The helper is run in
production, so what matters is that it refuses a live key, and that what it opens and sends is the
app's own."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl

import pytest
import respx
from pydantic import SecretStr

from scripts.rehearse_billing import RehearsalError, open_checkout, send_renewal_notice
from tests.fixtures.stripe.webhook import STRIPE_API
from upmovies.config import Settings, get_settings
from upmovies.mail import MailGateway, NoopTransport

EMAIL = "support+clock-a@example.com"
RENEWS = datetime(2099, 6, 15, 19, 5, tzinfo=UTC)


@pytest.fixture
def settings() -> Settings:
    return get_settings().model_copy(
        update={
            "billing_enabled": False,
            "stripe_secret_key": SecretStr("sk_test_under_test"),
            "stripe_price_monthly": "price_monthly",
            "stripe_price_annual": "price_annual",
            "support_email": "Backlotter <support@example.com>",
        }
    )


@pytest.fixture
def checkout():
    with respx.mock(base_url=STRIPE_API) as router:
        yield router.post("/checkout/sessions").respond(
            json={"id": "cs_1", "object": "checkout.session", "url": "https://checkout.test/cs_1"}
        )


def _sent(route: respx.Route) -> dict[str, str]:
    return dict(parse_qsl(route.calls.last.request.content.decode()))


@pytest.mark.parametrize("key", ["sk_live_1", "rk_live_1", None])
async def test_it_refuses_a_key_that_is_not_a_test_key(session, session_factory, settings, key):
    refused = settings.model_copy(update={"stripe_secret_key": SecretStr(key) if key else None})

    with pytest.raises(RehearsalError, match="test key"):
        await open_checkout(session, plan="monthly", email=EMAIL, settings=refused)
    async with MailGateway(refused, transport=NoopTransport()) as mailer:
        with pytest.raises(RehearsalError, match="test key"):
            await send_renewal_notice(session_factory, email=EMAIL, mailer=mailer, settings=refused)


async def test_an_accounts_first_checkout_opens_with_billing_off(
    session, settings, checkout, make_user
):
    user = await make_user(email=EMAIL)

    url = await open_checkout(session, plan="annual", email=EMAIL, settings=settings)

    assert url == "https://checkout.test/cs_1"
    sent = _sent(checkout)
    assert sent["line_items[0][price]"] == "price_annual"
    assert sent["subscription_data[trial_period_days]"] == "14"
    assert sent["client_reference_id"] == str(user.id)


async def test_a_returning_accounts_checkout_has_no_second_trial(
    session, settings, checkout, make_user, make_subscription
):
    user = await make_user(email=EMAIL)
    await make_subscription(user, paid_until=RENEWS, status="canceled")

    await open_checkout(session, plan="monthly", email=EMAIL, settings=settings)

    sent = _sent(checkout)
    assert sent["client_reference_id"] == str(user.id)
    assert "subscription_data[trial_period_days]" not in sent


async def test_an_address_without_an_account_is_an_error(session, session_factory, settings):
    with pytest.raises(RehearsalError, match="no account"):
        await open_checkout(session, plan="monthly", email=EMAIL, settings=settings)
    async with MailGateway(settings, transport=NoopTransport()) as mailer:
        with pytest.raises(RehearsalError, match="no subscription"):
            await send_renewal_notice(
                session_factory, email=EMAIL, mailer=mailer, settings=settings
            )


@pytest.mark.parametrize(("plan", "amount"), [("monthly", 400), ("annual", 4000)])
async def test_a_renewal_notice_goes_as_if_on_its_own_day(
    session, session_factory, settings, make_user, make_subscription, plan, amount
):
    user = await make_user(email=EMAIL)
    subscription = await make_subscription(user, paid_until=RENEWS, plan=plan)
    subscription.current_period_end = RENEWS
    subscription.started_at = RENEWS - timedelta(days=45)
    subscription.unit_amount = amount
    await session.commit()

    transport = NoopTransport()
    async with MailGateway(settings, transport=transport) as mailer:
        first = await send_renewal_notice(
            session_factory, email=EMAIL, mailer=mailer, settings=settings
        )
        again = await send_renewal_notice(
            session_factory, email=EMAIL, mailer=mailer, settings=settings
        )

    # Not late: an annual notice counted from any other day would be.
    assert (first.sent, first.late, first.failures) == (1, 0, 0)
    assert again.sent == 0
    assert [mail.to for mail in transport.sent] == [EMAIL]
    await session.refresh(subscription)
    assert subscription.renewal_notice_for == RENEWS
