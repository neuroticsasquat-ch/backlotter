"""The renewal notices (NEU-3420, SB-20 to SB-23): who is mailed before a renewal, on which day,
and once. The pass runs on a clock the test sets; the last tests run it as the purge job does."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from tests.fixtures.stripe import stripe_object, ts
from tests.fixtures.stripe.webhook import STRIPE_API
from upmovies import pipeline_run
from upmovies.app.models import User
from upmovies.billing.models import Subscription
from upmovies.billing.renewal_notice import RenewalNoticeResult, run_renewal_notice_pass
from upmovies.config import Settings, get_settings
from upmovies.ingest.models import IngestRun
from upmovies.ingest.runs import create_run
from upmovies.mail import Envelope, MailError, MailGateway, MessageId, NoopTransport

# In the afternoon on the US east coast.
RENEWS = datetime(2027, 6, 15, 19, 5, tzinfo=UTC)
# The purge job's hour.
JOB_HOUR = datetime(2027, 6, 15, 7, 0, tzinfo=UTC)


def days_before(days: int) -> datetime:
    """When the job runs, `days` calendar days before `RENEWS`."""
    return JOB_HOUR - timedelta(days=days)


@pytest.fixture
def settings() -> Settings:
    return get_settings().model_copy(
        update={
            "stripe_secret_key": SecretStr("key-under-test"),
            "support_email": "Backlotter <support@example.com>",
            "product_name": "Backlotter",
            "public_base_url": "https://example.com",
        }
    )


@pytest.fixture
def subscriber(session, make_user, make_subscription):
    """An account with an active subscription that renews at `RENEWS`. Anything in `mirror` is set
    on its row. It began 100 days before, so no anniversary is near."""

    async def _make(name: str = "ada", *, plan: str, purge_after=None, **mirror: Any):
        user = await make_user(email=f"{name}@example.com", purge_after=purge_after)
        subscription = await make_subscription(user, paid_until=RENEWS, plan=plan)
        values = {
            "current_period_end": RENEWS,
            "started_at": RENEWS - timedelta(days=100),
            "unit_amount": 4000 if plan == "annual" else 400,
            **mirror,
        }
        for column, value in values.items():
            setattr(subscription, column, value)
        await session.commit()
        return subscription

    return _make


@pytest.fixture
def notify(session, session_factory, settings):
    """Run the pass at `now`. Returns its result and the mails it sent."""

    async def _notify(
        now: datetime, *, transport: Any = None, threshold: int = 10, **overrides: Any
    ) -> tuple[RenewalNoticeResult, list[Envelope]]:
        pass_settings = settings.model_copy(update=overrides)
        transport = transport or NoopTransport()
        run_id = await create_run(session, kind="purge")
        await session.commit()
        async with MailGateway(pass_settings, transport=transport) as mailer:
            result = await run_renewal_notice_pass(
                session_factory=session_factory,
                run_id=run_id,
                mailer=mailer,
                settings=pass_settings,
                failure_threshold=threshold,
                now=now,
            )
        return result, transport.sent

    return _notify


async def _notified_for(session, subscription: Subscription) -> datetime | None:
    await session.refresh(subscription)
    return subscription.renewal_notice_for


@pytest.mark.parametrize(("plan", "day"), [("annual", 30), ("monthly", 7)])
async def test_a_notice_goes_on_its_day_and_not_the_day_before(
    session, subscriber, notify, plan, day
):
    subscription = await subscriber(plan=plan)

    early, sent = await notify(days_before(day + 1))
    assert (early, sent) == (RenewalNoticeResult(), [])
    assert await _notified_for(session, subscription) is None

    result, sent = await notify(days_before(day))
    assert [mail.to for mail in sent] == ["ada@example.com"]
    assert result == RenewalNoticeResult(sent=1)
    assert result.error is None
    assert await _notified_for(session, subscription) == RENEWS


async def test_the_lead_times_are_settings(subscriber, notify):
    await subscriber("annual", plan="annual")
    await subscriber("monthly", plan="monthly")

    _, sent = await notify(
        days_before(10), renewal_notice_days_annual=9, renewal_notice_days_monthly=10
    )

    assert [mail.to for mail in sent] == ["monthly@example.com"]


async def test_one_renewal_is_notified_once_and_the_next_one_again(session, subscriber, notify):
    subscription = await subscriber(plan="annual")
    await notify(days_before(30))

    for again in (days_before(30) + timedelta(hours=3), days_before(29), days_before(7)):
        assert await notify(again) == (RenewalNoticeResult(), [])

    subscription.current_period_end = RENEWS.replace(year=2028)
    await session.commit()
    result, _ = await notify(datetime(2028, 5, 16, 7, 0, tzinfo=UTC))
    assert result.sent == 1


@pytest.mark.parametrize(
    "state",
    [
        {"cancel_at_period_end": True},
        {"status": "past_due"},
        {"status": "trialing"},
        {"status": "canceled"},
        {"purge_after": RENEWS},
    ],
    ids=["set to cancel", "past due", "trialing", "ended", "pending deletion"],
)
@pytest.mark.parametrize("plan", ["annual", "monthly"])
async def test_nobody_is_told_of_a_renewal_that_will_not_happen(subscriber, notify, plan, state):
    await subscriber(plan=plan, **state)

    assert await notify(days_before(5)) == (RenewalNoticeResult(), [])


async def test_a_period_that_has_ended_is_not_notified(subscriber, notify):
    """The mirror can be behind, when the renewal's event is late and Stripe could not be read."""
    await subscriber(plan="annual")

    assert await notify(RENEWS + timedelta(minutes=1)) == (RenewalNoticeResult(), [])


async def test_a_monthly_subscriber_is_told_once_at_30_days_of_the_twelfth_renewal(
    subscriber, notify
):
    """SB-22: eleven months old, and in place of that month's 7-day notice."""
    await subscriber(plan="monthly", started_at=RENEWS.replace(year=2026))

    assert await notify(days_before(31)) == (RenewalNoticeResult(), [])
    result, sent = await notify(days_before(30))
    assert (result.sent, len(sent)) == (1, 1)
    assert await notify(days_before(7)) == (RenewalNoticeResult(), [])


@pytest.mark.parametrize(
    ("started_at", "at_30_days"),
    [
        pytest.param(datetime(2026, 7, 15, 19, 5, tzinfo=UTC), False, id="eleventh renewal"),
        pytest.param(datetime(2026, 5, 15, 19, 5, tzinfo=UTC), False, id="thirteenth renewal"),
        pytest.param(datetime(2025, 6, 15, 19, 5, tzinfo=UTC), True, id="second anniversary"),
        # Began July 1, first charged July 15: the month from June 15 passes the anniversary.
        pytest.param(datetime(2026, 7, 1, 19, 5, tzinfo=UTC), True, id="after a trial"),
        pytest.param(datetime(2026, 6, 1, 19, 5, tzinfo=UTC), False, id="a month after that"),
        pytest.param(datetime(2027, 6, 1, 19, 5, tzinfo=UTC), False, id="its first renewal"),
        pytest.param(None, False, id="start not read yet"),
    ],
)
async def test_which_monthly_renewal_passes_twelve_months(
    subscriber, notify, started_at, at_30_days
):
    await subscriber(plan="monthly", started_at=started_at)

    result, _ = await notify(days_before(30))

    assert result.sent == int(at_30_days)


async def test_the_month_that_passes_twelve_months_can_run_into_the_next_year(subscriber, notify):
    await subscriber(
        plan="monthly",
        started_at=datetime(2026, 1, 3, 19, 5, tzinfo=UTC),
        current_period_end=datetime(2026, 12, 17, 19, 5, tzinfo=UTC),
    )

    result, _ = await notify(datetime(2026, 11, 17, 7, 0, tzinfo=UTC))

    assert result.sent == 1


@pytest.mark.parametrize(
    ("started_at", "eleventh", "twelfth"),
    [
        # 8 PM on February 28 in New York. The twelfth renewal is there on February 29.
        pytest.param(
            datetime(2027, 3, 1, 1, 0, tzinfo=UTC),
            datetime(2028, 2, 1, 1, 0, tzinfo=UTC),
            datetime(2028, 3, 1, 1, 0, tzinfo=UTC),
            id="leap day",
        ),
        # 11:30 PM on March 12, before the clocks change that year and after they do in the next.
        pytest.param(
            datetime(2027, 3, 13, 4, 30, tzinfo=UTC),
            datetime(2028, 2, 13, 4, 30, tzinfo=UTC),
            datetime(2028, 3, 13, 4, 30, tzinfo=UTC),
            id="clocks changed",
        ),
    ],
)
async def test_months_are_counted_as_stripe_counts_them(
    session, subscriber, notify, started_at, eleventh, twelfth
):
    subscription = await subscriber(
        plan="monthly", started_at=started_at, current_period_end=eleventh
    )
    assert (await notify(eleventh - timedelta(days=20)))[0].sent == 0

    subscription.current_period_end = twelfth
    await session.commit()
    assert (await notify(twelfth - timedelta(days=20)))[0].sent == 1


async def test_a_short_month_does_not_hide_the_anniversary(subscriber, notify):
    """Began March 29 and billed on the 31st since a plan switch: from February 29 the month runs
    to March 31, past the anniversary, though the mirror's dates alone say March 29."""
    await subscriber(
        plan="monthly",
        started_at=datetime(2027, 3, 29, 16, 0, tzinfo=UTC),
        current_period_end=datetime(2028, 2, 29, 16, 0, tzinfo=UTC),
    )

    result, _ = await notify(datetime(2028, 2, 5, 7, 0, tzinfo=UTC))

    assert result.sent == 1


async def test_a_monthly_notice_is_never_late(subscriber, notify):
    """A month from February 15 has 28 days, so its notice cannot go at 30."""
    await subscriber(plan="monthly", started_at=RENEWS.replace(year=2026))

    result, _ = await notify(days_before(28))

    assert result == RenewalNoticeResult(sent=1)


@pytest.mark.parametrize("day", [29, 28, 1])
async def test_an_annual_notice_that_missed_its_day_still_goes_and_is_an_error(
    subscriber, notify, day
):
    await subscriber(plan="annual")

    result, sent = await notify(days_before(day))

    assert len(sent) == 1
    assert result == RenewalNoticeResult(sent=1, late=1)
    assert result.error == "1 annual renewal notice(s) went out late"


@pytest.mark.parametrize(
    ("plan", "amount", "term"),
    [("annual", "$40.00 a year", "another year"), ("monthly", "$4.00 a month", "another month")],
)
async def test_what_a_notice_says(subscriber, notify, plan, amount, term):
    await subscriber(plan=plan)

    _, [mail] = await notify(days_before(7))

    assert mail.subject == "Your Backlotter subscription renews on Tuesday, June 15, 2027"
    assert mail.reply_to == "Backlotter <support@example.com>"
    text, html = (" ".join(part.split()) for part in (mail.text, mail.html))
    html = html.replace("<strong>", "").replace("</strong>", "")
    for part in (text, html):
        for said in (
            "Your Backlotter subscription",
            "will renew automatically on Tuesday, June 15, 2027, unless you cancel it",
            "The last day to cancel is Tuesday, June 15, 2027. Cancel before 3:05 PM Eastern time",
            amount,
            term,
            "choose Manage subscription",
            "https://example.com/me/settings",
            "https://example.com/terms",
        ):
            assert said in part
        words = re.sub(r"</?a\b[^>]*>", "", part)
        assert (
            "Questions? Write to support@example.com, or see https://example.com/support." in words
        )


async def test_the_day_is_the_one_in_the_us(subscriber, notify):
    """02:30 on June 16 in UTC is the evening of June 15 there. The later date, as the last day to
    cancel, would be a day too late."""
    await subscriber(plan="annual", current_period_end=datetime(2027, 6, 16, 2, 30, tzinfo=UTC))

    result, [mail] = await notify(days_before(30))

    assert result.late == 0
    assert "The last day to cancel is Tuesday, June 15, 2027" in mail.text
    assert "10:30 PM Eastern time" in mail.text


class _Refuses(NoopTransport):
    """A provider that refuses mail to one address, or to every one."""

    def __init__(self, address: str | None = None) -> None:
        super().__init__()
        self.address = address
        self.attempts = 0

    async def send(self, envelope: Envelope) -> MessageId:
        self.attempts += 1
        if self.address in (None, envelope.to):
            raise MailError("refused")
        return await super().send(envelope)


async def test_a_notice_that_fails_is_tried_again_and_stops_no_other(session, subscriber, notify):
    refused = await subscriber("refused", plan="annual")
    await subscriber("other", plan="annual")

    result, sent = await notify(days_before(30), transport=_Refuses("refused@example.com"))

    assert [mail.to for mail in sent] == ["other@example.com"]
    assert result.error == "1 renewal notice(s) could not be sent"
    assert await _notified_for(session, refused) is None
    _, sent = await notify(days_before(29))
    assert [mail.to for mail in sent] == ["refused@example.com"]


async def test_a_mail_outage_stops_the_step(subscriber, notify):
    for name in ("one", "two", "three"):
        await subscriber(name, plan="annual")
    transport = _Refuses()

    result, _ = await notify(days_before(30), transport=transport, threshold=2)

    assert transport.attempts == 2
    assert result.error == (
        "2 renewal notice(s) could not be sent; "
        "renewal notices aborted after 2 consecutive failures, 1 not tried"
    )


@pytest.mark.parametrize(
    ("overrides", "mirror"), [({"support_email": ""}, {}), ({}, {"unit_amount": None})]
)
async def test_a_notice_that_would_leave_something_out_is_not_sent(
    session, subscriber, notify, overrides, mirror
):
    subscription = await subscriber(plan="annual", **mirror)

    result, sent = await notify(days_before(30), **overrides)

    assert (result.failures, sent) == (1, [])
    assert await _notified_for(session, subscription) is None


async def test_the_purge_job_notifies_from_what_the_reconcile_read_and_fails_on_a_late_one(
    session, settings, subscriber, monkeypatch
):
    """The row has neither a start nor a price, as one written before the columns were."""
    renews = datetime.now(UTC).replace(microsecond=0) + timedelta(days=28)
    subscription = await subscriber(
        plan="annual", current_period_end=renews, started_at=None, unit_amount=None
    )
    user = await session.get_one(User, subscription.user_id)
    subscription.paid_until = user.entitled_until = renews
    await session.commit()
    in_stripe = stripe_object(
        "subscription",
        id=subscription.stripe_subscription_id,
        customer=subscription.stripe_customer_id,
        start_date=ts(renews - timedelta(days=365)),
    )
    item = in_stripe["items"]["data"][0]
    item["current_period_end"] = ts(renews)
    item["price"]["unit_amount"] = 3500
    item["price"]["recurring"]["interval"] = "year"
    transport = NoopTransport()
    monkeypatch.setattr(
        "upmovies.pipeline_run.MailGateway", lambda s: MailGateway(s, transport=transport)
    )
    run_id = await create_run(session, kind="purge")
    await session.commit()

    with respx.mock(base_url=STRIPE_API) as router:
        router.get(f"/subscriptions/{in_stripe['id']}").mock(
            return_value=httpx.Response(200, json=in_stripe)
        )
        await pipeline_run.run_purge_stage(run_id, settings)

    [mail] = transport.sent
    assert "$35.00 a year" in mail.text
    assert await _notified_for(session, subscription) == renews
    assert subscription.started_at == renews - timedelta(days=365)
    run = await session.get_one(IngestRun, run_id, populate_existing=True)
    assert run.status == "failed"
    assert run.error == "1 annual renewal notice(s) went out late"
    assert run.detail is not None
    assert run.detail.endswith("renewal notices: 1 sent, 1 late, 0 failed")
