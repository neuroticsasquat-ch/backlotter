"""`checkout.session.completed` (NEU-3414): whose a purchase becomes, and the one mail that says
so. The account is the one the session names, and never the one that holds the address typed in
Checkout (FT-14): `completed` gives an address that is nobody's unless a test says otherwise.

Stripe is a set of objects served over respx through the real gateway. `sub_2` is the new purchase
(`tests/fixtures/stripe`), and `sub_1` the one an account may already have."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
import respx
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.fixtures.stripe import PERIOD_END, stripe_object, ts
from tests.fixtures.stripe.webhook import STRIPE_API, SUPPORT_EMAIL, an_event, deliver
from upmovies.app.models import User
from upmovies.billing.models import StripeEvent, Subscription
from upmovies.config import get_settings

ACCOUNT = "account@example.com"
# What the buyer typed in Checkout.
TYPED = "typed@example.com"
SUPPORT_LINE = f"see {get_settings().public_base_url.rstrip('/')}/support."
ACTIVE_SUBJECT = "Your Backlotter subscription is active"
PAST = datetime(2026, 1, 1, tzinfo=UTC)


class Stripe:
    """What Stripe holds, and what it was asked to do, in order."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.subscriptions = {
            "sub_1": stripe_object("subscription"),
            "sub_2": stripe_object(
                "subscription",
                id="sub_2",
                customer="cus_2",
                status="trialing",
                trial_end=ts(PERIOD_END),
            ),
        }
        # Paid invoices of `sub_2`. None: it began with a trial.
        self.paid_invoices: list[dict[str, Any]] = []
        self.changes: list[str] = []
        self.retrieve = router.get(path__regex=r"/subscriptions/(?P<id>\w+)$").mock(
            side_effect=lambda _, id: httpx.Response(200, json=self.subscriptions[id])
        )
        router.delete(path__regex=r"/subscriptions/(?P<id>\w+)$").mock(side_effect=self._cancel)
        router.get("/invoices", params={"subscription": "sub_2"}).mock(
            side_effect=lambda _: httpx.Response(
                200, json={"object": "list", "data": self.paid_invoices, "has_more": False}
            )
        )
        self.refund = router.post("/refunds").mock(side_effect=self._refund)

    def _cancel(self, request: httpx.Request, id: str) -> httpx.Response:
        assert self.subscriptions[id]["status"] != "canceled", "Stripe refuses a second cancel"
        self.changes.append(f"cancel {id}")
        self.subscriptions[id]["status"] = "canceled"
        self.subscriptions[id]["cancellation_details"]["comment"] = request.url.params.get(
            "cancellation_details[comment]"
        )
        return httpx.Response(200, json=self.subscriptions[id])

    def _refund(self, request: httpx.Request) -> httpx.Response:
        self.changes.append(f"refund {dict(parse_qsl(request.content.decode()))}")
        return httpx.Response(200, json={"id": "re_1", "object": "refund"})

    def charged_at_once(self) -> None:
        """`sub_2` was sold without a trial, as to an account that has had one."""
        self.subscriptions["sub_2"].update(status="active", trial_end=None)
        self.paid_invoices = [stripe_object("invoice", id="in_2")]


@pytest.fixture
def stripe() -> Iterator[Stripe]:
    with respx.mock(base_url=STRIPE_API, assert_all_called=False) as router:
        yield Stripe(router)


@pytest.fixture
def client(stripe_webhook_client) -> AsyncClient:
    return stripe_webhook_client


@pytest.fixture
async def account(make_user) -> User:
    """A free account, which opened the Checkout."""
    return await make_user(email=ACCOUNT)


def completed(
    user: User | None,
    *,
    country: str = "US",
    email: str = TYPED,
    event_id: str = "evt_1",
    **overrides: Any,
) -> dict[str, Any]:
    """The event for a Checkout that `user` opened, or that names no account."""
    checkout = stripe_object(
        "checkout_session",
        **{"client_reference_id": str(user.id) if user is not None else None, **overrides},
    )
    checkout["customer_details"]["email"] = email
    checkout["customer_details"]["address"]["country"] = country
    return an_event("checkout.session.completed", checkout, id=event_id)


async def accounts(session: AsyncSession) -> list[User]:
    await session.rollback()
    stmt = select(User).order_by(User.created_at).execution_options(populate_existing=True)
    return list(await session.scalars(stmt))


async def mirrors(session: AsyncSession) -> dict[Any, str]:
    """Each account's subscription, by account."""
    rows = await session.execute(select(Subscription.user_id, Subscription.stripe_subscription_id))
    return {row.user_id: row.stripe_subscription_id for row in rows}


async def customers(session: AsyncSession) -> tuple[str, list[str]]:
    """The one mirror's Stripe customer, and the account's others, which the purge deletes too."""
    await session.rollback()
    stmt = select(Subscription).execution_options(populate_existing=True)
    mirror = (await session.scalars(stmt)).one()
    return mirror.stripe_customer_id, mirror.other_stripe_customer_ids


# --- the account it goes on -----------------------------------------------------


async def test_a_purchase_goes_on_the_account_that_opened_the_checkout(
    client, session, stripe, mailbox, account
):
    assert (await deliver(client, completed(account))).status_code == 200

    [user] = await accounts(session)
    assert user.id == account.id
    assert user.entitled_until == PERIOD_END
    assert await mirrors(session) == {user.id: "sub_2"}
    mirror = await session.scalar(select(Subscription))
    assert (mirror.status, mirror.stripe_customer_id) == ("trialing", "cus_2")
    assert mirror.paid_until == PERIOD_END
    assert stripe.changes == []
    [mail] = mailbox.sent
    assert mail.to == ACCOUNT
    assert mail.subject == ACTIVE_SUBJECT
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text


async def test_the_address_typed_in_checkout_names_nobody(
    client, session, stripe, mailbox, account, make_user
):
    """Even when another account holds it."""
    other = await make_user(email=TYPED)

    await deliver(client, completed(account))

    assert await mirrors(session) == {account.id: "sub_2"}
    await session.refresh(other)
    assert other.entitled_until is None
    assert [mail.to for mail in mailbox.sent] == [ACCOUNT]


async def test_an_account_pending_deletion_is_subscribed_and_stays_pending(
    client, session, stripe, mailbox, make_user
):
    purge_after = datetime(2099, 3, 1, tzinfo=UTC)
    user = await make_user(email=ACCOUNT, purge_after=purge_after)

    await deliver(client, completed(user))

    [account] = await accounts(session)
    assert (account.purge_after, account.entitled_until) == (purge_after, PERIOD_END)
    assert await mirrors(session) == {user.id: "sub_2"}
    assert [mail.subject for mail in mailbox.sent] == [ACTIVE_SUBJECT]


async def test_a_new_subscription_takes_the_place_of_an_ended_one(
    client, session, stripe, mailbox, account, make_subscription
):
    ended = await make_subscription(account, paid_until=PAST, status="canceled")
    first_customer = ended.stripe_customer_id
    stripe.charged_at_once()

    await deliver(client, completed(account))

    [user] = await accounts(session)
    assert user.entitled_until == PERIOD_END
    assert await mirrors(session) == {user.id: "sub_2"}
    assert await customers(session) == ("cus_2", [first_customer])
    assert stripe.changes == []
    assert [mail.subject for mail in mailbox.sent] == [ACTIVE_SUBJECT]


async def test_a_trial_that_completes_after_another_subscription_ended_is_kept(
    client, session, stripe, mailbox, account, make_subscription
):
    """Whether there is a trial is settled when the Checkout is opened (FT-16), so one opened
    before the account's first subscription keeps what its page offered."""
    await make_subscription(account, paid_until=PAST, status="canceled")

    await deliver(client, completed(account))

    assert stripe.changes == []
    assert await mirrors(session) == {account.id: "sub_2"}
    assert [mail.subject for mail in mailbox.sent] == [ACTIVE_SUBJECT]


# --- no account (FT-15) ---------------------------------------------------------

NOBODY = "7b0f5a0e-9c9b-4f6e-8a36-0d6a1f0a0001"


@pytest.mark.parametrize("charged", [False, True], ids=["in its trial", "charged"])
@pytest.mark.parametrize("reference", [None, NOBODY, "not-an-id"])
async def test_a_purchase_naming_no_account_is_undone_and_reported(
    client, session, stripe, mailbox, caplog, make_user, reference, charged
):
    """Nothing is given to the account that holds the typed address, and nobody is mailed."""
    holder = await make_user(email=TYPED)
    if charged:
        stripe.charged_at_once()

    r = await deliver(client, completed(None, client_reference_id=reference))

    assert r.status_code == 200
    refund = ["refund {'payment_intent': 'pi_1'}"] if charged else []
    assert stripe.changes == ["cancel sub_2", *refund]
    assert [user.id for user in await accounts(session)] == [holder.id]
    assert await mirrors(session) == {}
    assert mailbox.sent == []
    [error] = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert "checkout cs_1 names no account" in error
    assert "sub_2" in error and "cus_2" in error
    assert ("refunded" in error) is charged
    # The log is kept longer, and read by more, than the address should be.
    assert TYPED not in error


async def test_a_purchase_naming_no_account_from_outside_the_us_is_not_mailed_either(
    client, session, stripe, mailbox
):
    await deliver(client, completed(None, country="CA"))

    assert stripe.changes == ["cancel sub_2"]
    assert await accounts(session) == []
    assert mailbox.sent == []


# --- the purchase confirmation (NEU-3440) ----------------------------------------


async def test_the_mail_confirms_the_subscription_stripe_returned(
    client, session, stripe, mailbox, account
):
    """An annual plan, in a trial that ends in New York's evening: the next day in UTC."""
    trial_end = ts(datetime(2099, 1, 15, 1, 5, tzinfo=UTC))
    subscription = stripe.subscriptions["sub_2"]
    subscription["trial_end"] = trial_end
    item = subscription["items"]["data"][0]
    item["current_period_end"] = trial_end
    item["price"]["unit_amount"] = 4000
    item["price"]["recurring"]["interval"] = "year"

    assert (await deliver(client, completed(account))).status_code == 200

    [mail] = mailbox.sent
    assert "Plan: Annual, $40.00 a year, plus any sales tax." in mail.text
    assert (
        "Free trial: your first charge is on Wednesday, January 14, 2099. "
        "Cancel before 8:05 PM Eastern time that day" in mail.text
    )
    assert "Every year we charge your card for the next year" in mail.text
    site = get_settings().public_base_url.rstrip("/")
    assert f"choose Manage subscription: {site}/me/settings" in mail.text
    assert f"Terms: {site}/terms" in mail.text


async def test_the_mail_for_a_purchase_without_a_trial_says_it_was_charged(
    client, session, stripe, mailbox, account
):
    stripe.charged_at_once()

    assert (await deliver(client, completed(account))).status_code == 200

    [mail] = mailbox.sent
    assert "Plan: Monthly, $4.00 a month, plus any sales tax." in mail.text
    # The period ends at midnight UTC on February 1, which is January 31 in New York.
    assert (
        "First charge: we charged your card when you subscribed. "
        "The next charge is on Saturday, January 31, 2099." in mail.text
    )
    assert "Free trial" not in mail.text


async def test_a_purchase_whose_price_cannot_be_stated_fails_loudly(
    client, session, stripe, mailbox, account
):
    """A confirmation without its price would be a silent fault. Stripe retries a 500."""
    stripe.subscriptions["sub_2"]["items"]["data"][0]["price"]["unit_amount"] = None

    assert (await deliver(client, completed(account))).status_code == 500

    assert await mirrors(session) == {}
    assert mailbox.sent == []


# --- an account that is subscribed already --------------------------------------


@pytest.fixture
async def subscriber(session, make_user, make_subscription) -> User:
    user = await make_user(email=ACCOUNT)
    mirror = await make_subscription(user, paid_until=PERIOD_END)
    mirror.stripe_subscription_id, mirror.stripe_customer_id = "sub_1", "cus_1"
    user.entitled_until = PERIOD_END
    await session.commit()
    return user


@pytest.mark.parametrize("charged", [False, True], ids=["in its trial", "charged"])
async def test_a_second_subscription_is_cancelled_and_refunded(
    client, session, stripe, mailbox, subscriber, charged
):
    if charged:
        stripe.charged_at_once()

    assert (await deliver(client, completed(subscriber))).status_code == 200

    refund = ["refund {'payment_intent': 'pi_1'}"] if charged else []
    assert stripe.changes == ["cancel sub_2", *refund]
    [account] = await accounts(session)
    assert account.entitled_until == PERIOD_END
    assert await mirrors(session) == {subscriber.id: "sub_1"}
    assert await customers(session) == ("cus_1", ["cus_2"])
    [mail] = mailbox.sent
    assert mail.to == ACCOUNT
    assert mail.subject == "You already have a Backlotter subscription"
    assert ("We refunded what it charged" in mail.text) is charged
    assert ("Nothing was charged" in mail.text) is not charged
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text


async def test_a_duplicate_reported_twice_is_remembered_once(client, session, stripe, subscriber):
    await deliver(client, completed(subscriber))
    await deliver(client, completed(subscriber, event_id="evt_2"))

    assert await customers(session) == ("cus_1", ["cus_2"])


async def test_a_subscribers_purchase_outside_the_us_leaves_its_customer_to_the_purge(
    client, session, stripe, mailbox, subscriber
):
    await deliver(client, completed(subscriber, country="CA"))

    assert await customers(session) == ("cus_1", ["cus_2"])
    assert [mail.subject for mail in mailbox.sent] == ["Backlotter subscriptions are US only"]


async def test_a_customer_with_no_mirror_to_be_kept_on_is_reported(
    client, session, stripe, account, caplog
):
    """An account that never had a subscription buys from outside the US."""
    await deliver(client, completed(account, country="CA"))

    assert await mirrors(session) == {}
    assert f"stripe customer cus_2 of user_id={account.id} will outlive the account" in caplog.text


async def test_a_purchase_that_ended_before_it_was_heard_of_leaves_its_customer_to_the_purge(
    client, session, stripe, mailbox, subscriber
):
    """As when a duplicate is cancelled, its event fails, and the first subscription ends before
    the retry."""
    stripe.subscriptions["sub_1"]["status"] = "canceled"
    stripe.subscriptions["sub_2"]["status"] = "canceled"

    await deliver(client, completed(subscriber))

    assert await mirrors(session) == {subscriber.id: "sub_1"}
    assert await customers(session) == ("cus_1", ["cus_2"])
    assert mailbox.sent == []


async def test_a_first_subscription_that_ended_unheard_does_not_refuse_the_second(
    client, session, stripe, mailbox, subscriber
):
    """The mirror says active. Stripe says it ended, and that event is still on its way."""
    stripe.subscriptions["sub_1"]["status"] = "canceled"
    stripe.charged_at_once()

    await deliver(client, completed(subscriber))

    assert stripe.changes == []
    assert await mirrors(session) == {subscriber.id: "sub_2"}
    assert [mail.subject for mail in mailbox.sent] == [ACTIVE_SUBJECT]


# --- outside the US -------------------------------------------------------------


@pytest.mark.parametrize("charged", [False, True], ids=["in its trial", "charged"])
async def test_a_buyer_outside_the_us_is_cancelled_and_told(
    client, session, stripe, mailbox, account, charged
):
    """The account stays free (FT-17)."""
    if charged:
        stripe.charged_at_once()

    assert (await deliver(client, completed(account, country="CA"))).status_code == 200

    refund = ["refund {'payment_intent': 'pi_1'}"] if charged else []
    assert stripe.changes == ["cancel sub_2", *refund]
    [user] = await accounts(session)
    assert (user.id, user.entitled_until) == (account.id, None)
    assert await mirrors(session) == {}
    [mail] = mailbox.sent
    assert mail.to == ACCOUNT
    assert mail.subject == "Backlotter subscriptions are US only"
    assert ("We refunded what it charged" in mail.text) is charged
    assert ("Nothing was charged" in mail.text) is not charged
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text


async def test_a_returning_account_outside_the_us_is_refunded_and_keeps_its_ended_subscription(
    client, session, stripe, mailbox, account, make_subscription
):
    """It has had its trial, so this purchase was charged at once (FT-17)."""
    ended = await make_subscription(account, paid_until=PAST, status="canceled")
    first, first_customer = ended.stripe_subscription_id, ended.stripe_customer_id
    stripe.charged_at_once()

    await deliver(client, completed(account, country="CA"))

    assert stripe.changes == ["cancel sub_2", "refund {'payment_intent': 'pi_1'}"]
    assert await mirrors(session) == {account.id: first}
    assert await customers(session) == (first_customer, ["cus_2"])
    [mail] = mailbox.sent
    assert mail.to == ACCOUNT
    assert "We refunded what it charged" in mail.text


# --- delivery -------------------------------------------------------------------


@pytest.mark.parametrize("second_id", ["evt_1", "evt_2"], ids=["replayed", "reported twice"])
async def test_a_completion_heard_twice_changes_nothing_more(
    client, session, stripe, mailbox, account, second_id
):
    await deliver(client, completed(account))

    r = await deliver(client, completed(account, event_id=second_id))

    assert r.status_code == 200
    assert await mirrors(session) == {account.id: "sub_2"}
    assert stripe.changes == []
    assert len(mailbox.sent) == 1


async def test_a_failure_leaves_no_access_and_no_mail_and_the_retry_has_both(
    client, session, stripe, mailbox, account
):
    works = stripe.retrieve.side_effect
    stripe.retrieve.side_effect = httpx.ConnectError("no route")

    assert (await deliver(client, completed(account))).status_code == 500
    assert await mirrors(session) == {}
    assert mailbox.sent == []

    stripe.retrieve.side_effect = works
    assert (await deliver(client, completed(account))).status_code == 200
    assert await mirrors(session) == {account.id: "sub_2"}
    assert len(mailbox.sent) == 1


async def test_a_retry_after_the_cancel_does_not_cancel_again(client, stripe, mailbox, account):
    """The cancel worked and the refund failed: Stripe would refuse a second cancel."""
    stripe.charged_at_once()
    works = stripe.refund.side_effect
    stripe.refund.side_effect = httpx.ConnectError("no route")
    assert (await deliver(client, completed(account, country="CA"))).status_code == 500

    stripe.refund.side_effect = works
    assert (await deliver(client, completed(account, country="CA"))).status_code == 200

    assert stripe.changes == ["cancel sub_2", "refund {'payment_intent': 'pi_1'}"]
    assert len(mailbox.sent) == 1


async def test_a_purchase_that_ended_before_it_was_heard_of_is_given_to_nobody(
    client, session, stripe, mailbox, account, caplog
):
    stripe.subscriptions["sub_2"]["status"] = "canceled"

    assert (await deliver(client, completed(account))).status_code == 200

    assert await mirrors(session) == {}
    assert mailbox.sent == []
    assert "sub_2 ended before it reached an account" in caplog.text


async def test_a_mail_that_cannot_be_sent_does_not_undo_the_purchase(
    client, session, stripe, monkeypatch, mailbox, account
):
    async def refuse(envelope):
        raise httpx.ConnectError("the mail provider is unreachable")

    monkeypatch.setattr(mailbox, "send", refuse)

    assert (await deliver(client, completed(account))).status_code == 200

    assert await mirrors(session) == {account.id: "sub_2"}
    assert await session.scalar(select(func.count()).select_from(StripeEvent)) == 1


async def test_a_checkout_that_sold_no_subscription_is_ignored(
    client, session, stripe, mailbox, account
):
    r = await deliver(client, completed(account, mode="payment", subscription=None))

    assert r.status_code == 200
    assert await mirrors(session) == {}
    assert stripe.changes == []
    assert mailbox.sent == []
