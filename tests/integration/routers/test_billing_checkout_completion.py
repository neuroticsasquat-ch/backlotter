"""`checkout.session.completed` (NEU-3414): whose a purchase becomes, and the one mail that says
so. Stripe is a set of objects served over respx through the real gateway. `sub_2` is the new
purchase (`tests/fixtures/stripe`), and `sub_1` the one an account may already have."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlparse

import httpx
import pytest
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tests.fixtures.stripe import PERIOD_END, stripe_object, ts
from tests.fixtures.stripe.webhook import STRIPE_API, SUPPORT_EMAIL, an_event, deliver
from upmovies.app import tokens
from upmovies.app.models import EmailToken, User, WaitlistEntry
from upmovies.app.repos import waitlist_repo
from upmovies.app.services import reset_service
from upmovies.billing.models import StripeEvent, Subscription
from upmovies.config import get_settings
from upmovies.main import app

BUYER = "buyer@example.com"
SUPPORT_LINE = f"see {get_settings().public_base_url.rstrip('/')}/support."
TRIAL_USED_SUBJECT = "Your Backlotter account has had its free trial"
NEW_PASSWORD = "correct horse battery"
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
async def visitor(session) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        yield c


def completed(
    *,
    country: str = "US",
    email: str = BUYER,
    name: str | None = "Ada Buyer",
    event_id: str = "evt_1",
    **overrides: Any,
) -> dict[str, Any]:
    checkout = stripe_object("checkout_session", **overrides)
    checkout["customer_details"].update(email=email, name=name)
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


def token_in(envelope) -> str:
    link = next(word for word in envelope.text.split() if "/set-password?" in word)
    return parse_qs(urlparse(link).query)["token"][0]


# --- no account -----------------------------------------------------------------


async def test_a_new_address_gets_an_account_with_access_and_a_set_password_mail(
    client, session, stripe, mailbox
):
    r = await deliver(client, completed())

    assert r.status_code == 200
    [user] = await accounts(session)
    assert (user.email, user.display_name) == (BUYER, "Ada Buyer")
    assert user.email_verified_at is None
    assert user.entitled_until == PERIOD_END
    assert await mirrors(session) == {user.id: "sub_2"}
    mirror = await session.scalar(select(Subscription))
    assert (mirror.status, mirror.stripe_customer_id) == ("trialing", "cus_2")
    assert mirror.paid_until == PERIOD_END
    assert stripe.changes == []
    [mail] = mailbox.sent
    assert mail.to == BUYER
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text
    assert "7 days" in mail.text
    assert token_in(mail)


async def test_the_set_password_link_opens_the_account_once(
    client, visitor, session, stripe, mailbox
):
    await deliver(client, completed())
    token = token_in(mailbox.sent[0])

    r = await visitor.post(
        "/auth/set-password", json={"token": token, "new_password": NEW_PASSWORD}
    )

    assert r.status_code == 200
    body = r.json()
    assert (body["email"], body["email_verified"], body["entitled"]) == (BUYER, True, True)
    # The session is real: the cookie jar the answer filled is what `/me` is asked with.
    assert (await visitor.get("/me")).json()["email"] == BUYER
    login = await visitor.post("/auth/login", json={"email": BUYER, "password": NEW_PASSWORD})
    assert login.status_code == 200

    again = await visitor.post(
        "/auth/set-password", json={"token": token, "new_password": "another password"}
    )
    assert (again.status_code, again.json()) == (400, {"detail": "invalid_token"})


async def test_an_expired_set_password_link_is_refused(client, visitor, session, stripe, mailbox):
    await deliver(client, completed())
    token = token_in(mailbox.sent[0])
    row = await session.get(EmailToken, token)
    row.expires_at = PAST
    await session.commit()

    r = await visitor.post(
        "/auth/set-password", json={"token": token, "new_password": NEW_PASSWORD}
    )

    assert (r.status_code, r.json()) == (400, {"detail": "invalid_token"})
    assert (await accounts(session))[0].email_verified_at is None


async def test_the_two_kinds_of_password_link_are_not_interchangeable(
    client, visitor, session, stripe, mailbox
):
    """A set-password link is not a reset link, and a reset leaves none behind."""
    await deliver(client, completed())
    welcome = {"token": token_in(mailbox.sent[0]), "new_password": NEW_PASSWORD}
    [user] = await accounts(session)
    reset = {
        "token": await reset_service.issue(session, user=user, settings=get_settings()),
        "new_password": NEW_PASSWORD,
    }

    assert (await visitor.post("/auth/reset", json=welcome)).status_code == 400
    assert (await visitor.post("/auth/set-password", json=reset)).status_code == 400

    assert (await visitor.post("/auth/reset", json=reset)).status_code == 204
    assert (await visitor.post("/auth/set-password", json=welcome)).status_code == 400


async def test_a_bare_waitlist_entry_becomes_the_new_accounts(client, session, stripe):
    await waitlist_repo.ensure_bare(
        session, email=BUYER.upper(), remove_token=tokens.new_waitlist_remove_token()
    )
    await session.commit()

    await deliver(client, completed())

    [user] = await accounts(session)
    [entry] = await session.scalars(select(WaitlistEntry))
    await session.refresh(entry)
    assert (entry.user_id, entry.email) == (user.id, None)


async def test_a_buyer_without_a_name_is_called_by_their_address(client, session, stripe):
    await deliver(client, completed(name=None))

    assert (await accounts(session))[0].display_name == "buyer"


# --- a known account ------------------------------------------------------------


@pytest.mark.parametrize("signed_in", [True, False], ids=["signed in", "known address"])
async def test_a_purchase_goes_on_the_account_the_buyer_already_has(
    client, session, stripe, mailbox, make_user, signed_in
):
    """Signed in, the session's ID names the account. The address is then only what the buyer
    typed, and here it is nobody's.

    The account never had a subscription, so it keeps the trial, signed in or not (NEU-3442)."""
    user = await make_user(email="account@example.com" if signed_in else BUYER.upper())

    event = completed(client_reference_id=str(user.id) if signed_in else None)
    assert (await deliver(client, event)).status_code == 200

    [account] = await accounts(session)
    assert account.id == user.id
    assert account.entitled_until == PERIOD_END
    assert await mirrors(session) == {user.id: "sub_2"}
    assert stripe.changes == []
    [mail] = mailbox.sent
    assert mail.to == account.email
    assert mail.subject == "Your Backlotter subscription is active"
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text


async def test_an_account_pending_deletion_is_subscribed_and_stays_pending(
    client, session, stripe, mailbox, make_user
):
    purge_after = datetime(2099, 3, 1, tzinfo=UTC)
    user = await make_user(email=BUYER, purge_after=purge_after)

    await deliver(client, completed())

    [account] = await accounts(session)
    assert (account.purge_after, account.entitled_until) == (purge_after, PERIOD_END)
    assert await mirrors(session) == {user.id: "sub_2"}
    assert [mail.subject for mail in mailbox.sent] == ["Your Backlotter subscription is active"]


async def test_a_new_subscription_takes_the_place_of_an_ended_one(
    client, session, stripe, mailbox, make_user, make_subscription
):
    user = await make_user(email=BUYER)
    ended = await make_subscription(user, paid_until=PAST, status="canceled")
    first_customer = ended.stripe_customer_id
    stripe.charged_at_once()

    await deliver(client, completed(client_reference_id=str(user.id)))

    [account] = await accounts(session)
    assert account.entitled_until == PERIOD_END
    assert await mirrors(session) == {user.id: "sub_2"}
    assert await customers(session) == ("cus_2", [first_customer])
    assert stripe.changes == []
    assert [mail.subject for mail in mailbox.sent] == ["Your Backlotter subscription is active"]


async def test_an_account_deleted_since_the_checkout_opened_is_made_again(
    client, session, stripe, mailbox
):
    await deliver(client, completed(client_reference_id="7b0f5a0e-9c9b-4f6e-8a36-0d6a1f0a0001"))

    [user] = await accounts(session)
    assert user.email == BUYER
    assert token_in(mailbox.sent[0])


# --- the purchase confirmation (NEU-3440) ----------------------------------------


@pytest.mark.parametrize("known", [False, True], ids=["new address", "known address"])
async def test_the_mail_confirms_the_subscription_stripe_returned(
    client, session, stripe, mailbox, make_user, known
):
    """An annual plan, in a trial that ends in New York's evening: the next day in UTC."""
    if known:
        await make_user(email=BUYER)
    trial_end = ts(datetime(2099, 1, 15, 1, 5, tzinfo=UTC))
    subscription = stripe.subscriptions["sub_2"]
    subscription["trial_end"] = trial_end
    item = subscription["items"]["data"][0]
    item["current_period_end"] = trial_end
    item["price"]["unit_amount"] = 4000
    item["price"]["recurring"]["interval"] = "year"

    assert (await deliver(client, completed())).status_code == 200

    [mail] = mailbox.sent
    assert ("/set-password?" in mail.text) is not known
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
    client, session, stripe, mailbox, make_user
):
    await make_user(email=BUYER)
    stripe.charged_at_once()

    assert (await deliver(client, completed())).status_code == 200

    [mail] = mailbox.sent
    assert "Plan: Monthly, $4.00 a month, plus any sales tax." in mail.text
    # The period ends at midnight UTC on February 1, which is January 31 in New York.
    assert (
        "First charge: we charged your card when you subscribed. "
        "The next charge is on Saturday, January 31, 2099." in mail.text
    )
    assert "Free trial" not in mail.text


async def test_a_purchase_whose_price_cannot_be_stated_fails_loudly(
    client, session, stripe, mailbox
):
    """A confirmation without its price would be a silent fault. Stripe retries a 500."""
    stripe.subscriptions["sub_2"]["items"]["data"][0]["price"]["unit_amount"] = None

    assert (await deliver(client, completed())).status_code == 500

    assert await accounts(session) == []
    assert mailbox.sent == []


# --- a known account that has had its trial (NEU-3442) ----------------------------


@pytest.mark.parametrize("signed_in", [True, False], ids=["signed in", "signed out"])
async def test_a_second_trial_is_cancelled_and_the_buyer_told_how_to_subscribe(
    client, session, stripe, mailbox, make_user, make_subscription, signed_in
):
    """Signed out, Checkout always carries the trial: the account is unknown until it completes."""
    address = "account@example.com" if signed_in else BUYER
    user = await make_user(email=address, entitled_until=PAST)
    ended = await make_subscription(user, paid_until=PAST, status="canceled")
    first, first_customer = ended.stripe_subscription_id, ended.stripe_customer_id

    event = completed(client_reference_id=str(user.id) if signed_in else None)
    assert (await deliver(client, event)).status_code == 200

    assert stripe.changes == ["cancel sub_2"]
    [account] = await accounts(session)
    assert account.entitled_until == PAST
    assert await mirrors(session) == {user.id: first}
    assert await customers(session) == (first_customer, ["cus_2"])
    [mail] = mailbox.sent
    assert mail.to == address
    assert mail.subject == TRIAL_USED_SUBJECT
    assert mail.reply_to == SUPPORT_EMAIL
    assert "It started with a 14-day free trial" in mail.text
    site = get_settings().public_base_url.rstrip("/")
    assert f"{site}/login?next=%2Fsubscribe" in mail.text.split()
    assert SUPPORT_LINE in mail.text


async def test_a_second_trial_heard_of_again_after_its_cancel_gets_the_same_mail(
    client, session, stripe, mailbox, make_user, make_subscription
):
    """By then it is `canceled` and no longer in trial, as when the first delivery failed after
    the cancel. The mark on it says whose cancel that was."""
    user = await make_user(email=BUYER)
    ended = await make_subscription(user, paid_until=PAST, status="canceled")
    first_customer = ended.stripe_customer_id

    await deliver(client, completed())
    assert (await deliver(client, completed(event_id="evt_2"))).status_code == 200

    assert stripe.changes == ["cancel sub_2"]
    assert await customers(session) == (first_customer, ["cus_2"])
    first, again = mailbox.sent
    assert first.subject == TRIAL_USED_SUBJECT
    assert again == first


# --- a known account that is subscribed already ---------------------------------


@pytest.fixture
async def subscriber(session, make_user, make_subscription) -> User:
    user = await make_user(email=BUYER, entitled_until=None)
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

    assert (await deliver(client, completed())).status_code == 200

    refund = ["refund {'payment_intent': 'pi_1'}"] if charged else []
    assert stripe.changes == ["cancel sub_2", *refund]
    [account] = await accounts(session)
    assert account.entitled_until == PERIOD_END
    assert await mirrors(session) == {subscriber.id: "sub_1"}
    assert await customers(session) == ("cus_1", ["cus_2"])
    [mail] = mailbox.sent
    assert mail.to == BUYER
    assert mail.subject == "You already have a Backlotter subscription"
    assert ("We refunded what it charged" in mail.text) is charged
    assert ("Nothing was charged" in mail.text) is not charged
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text


async def test_a_duplicate_reported_twice_is_remembered_once(client, session, stripe, subscriber):
    await deliver(client, completed())
    await deliver(client, completed(event_id="evt_2"))

    assert await customers(session) == ("cus_1", ["cus_2"])


async def test_a_subscribers_purchase_outside_the_us_leaves_its_customer_to_the_purge(
    client, session, stripe, mailbox, subscriber
):
    await deliver(client, completed(country="CA"))

    assert await customers(session) == ("cus_1", ["cus_2"])
    assert [mail.subject for mail in mailbox.sent] == ["Backlotter subscriptions are US only"]


async def test_a_customer_with_no_mirror_to_be_kept_on_is_reported(
    client, session, stripe, make_user, caplog
):
    """An account that never had a subscription buys from outside the US."""
    user = await make_user(email=BUYER)

    await deliver(client, completed(country="CA"))

    assert await mirrors(session) == {}
    assert f"stripe customer cus_2 of user_id={user.id} will outlive the account" in caplog.text


async def test_a_purchase_that_ended_before_it_was_heard_of_leaves_its_customer_to_the_purge(
    client, session, stripe, mailbox, subscriber
):
    """As when a duplicate is cancelled, its event fails, and the first subscription ends before
    the retry."""
    stripe.subscriptions["sub_1"]["status"] = "canceled"
    stripe.subscriptions["sub_2"]["status"] = "canceled"

    await deliver(client, completed())

    assert await mirrors(session) == {subscriber.id: "sub_1"}
    assert await customers(session) == ("cus_1", ["cus_2"])
    assert mailbox.sent == []


async def test_a_first_subscription_that_ended_unheard_does_not_refuse_the_second(
    client, session, stripe, mailbox, subscriber
):
    """The mirror says active. Stripe says it ended, and that event is still on its way."""
    stripe.subscriptions["sub_1"]["status"] = "canceled"
    stripe.charged_at_once()

    await deliver(client, completed())

    assert stripe.changes == []
    assert await mirrors(session) == {subscriber.id: "sub_2"}
    assert [mail.subject for mail in mailbox.sent] == ["Your Backlotter subscription is active"]


async def test_a_second_trial_after_a_first_subscription_ended_unheard_is_not_a_duplicate(
    client, session, stripe, mailbox, subscriber
):
    """Nothing of the account's still runs, so the buyer is told of the trial, not a duplicate."""
    stripe.subscriptions["sub_1"]["status"] = "canceled"

    await deliver(client, completed())

    assert stripe.changes == ["cancel sub_2"]
    assert await mirrors(session) == {subscriber.id: "sub_1"}
    assert [mail.subject for mail in mailbox.sent] == [TRIAL_USED_SUBJECT]


# --- outside the US -------------------------------------------------------------


@pytest.mark.parametrize("charged", [False, True], ids=["in its trial", "charged"])
async def test_a_buyer_outside_the_us_is_cancelled_and_told(
    client, session, stripe, mailbox, charged
):
    if charged:
        stripe.charged_at_once()

    assert (await deliver(client, completed(country="CA"))).status_code == 200

    refund = ["refund {'payment_intent': 'pi_1'}"] if charged else []
    assert stripe.changes == ["cancel sub_2", *refund]
    assert await accounts(session) == []
    assert await mirrors(session) == {}
    [mail] = mailbox.sent
    assert mail.to == BUYER
    assert mail.subject == "Backlotter subscriptions are US only"
    assert ("We refunded what it charged" in mail.text) is charged
    assert mail.reply_to == SUPPORT_EMAIL
    assert SUPPORT_LINE in mail.text


# --- delivery -------------------------------------------------------------------


@pytest.mark.parametrize("second_id", ["evt_1", "evt_2"], ids=["replayed", "reported twice"])
async def test_a_completion_heard_twice_changes_nothing_more(
    client, session, stripe, mailbox, second_id
):
    await deliver(client, completed())

    r = await deliver(client, completed(event_id=second_id))

    assert r.status_code == 200
    [user] = await accounts(session)
    assert await mirrors(session) == {user.id: "sub_2"}
    assert stripe.changes == []
    assert len(mailbox.sent) == 1


async def test_a_failure_leaves_no_account_and_no_mail_and_the_retry_has_both(
    client, session, stripe, mailbox
):
    works = stripe.retrieve.side_effect
    stripe.retrieve.side_effect = httpx.ConnectError("no route")

    assert (await deliver(client, completed())).status_code == 500
    assert await accounts(session) == []
    assert mailbox.sent == []

    stripe.retrieve.side_effect = works
    assert (await deliver(client, completed())).status_code == 200
    assert len(await accounts(session)) == 1
    assert len(mailbox.sent) == 1


async def test_a_retry_after_the_cancel_does_not_cancel_again(client, session, stripe, mailbox):
    """The cancel worked and the refund failed: Stripe would refuse a second cancel."""
    stripe.charged_at_once()
    works = stripe.refund.side_effect
    stripe.refund.side_effect = httpx.ConnectError("no route")
    assert (await deliver(client, completed(country="CA"))).status_code == 500

    stripe.refund.side_effect = works
    assert (await deliver(client, completed(country="CA"))).status_code == 200

    assert stripe.changes == ["cancel sub_2", "refund {'payment_intent': 'pi_1'}"]
    assert len(mailbox.sent) == 1


async def test_a_purchase_that_ended_before_it_was_heard_of_is_given_to_nobody(
    client, session, stripe, mailbox, caplog
):
    stripe.subscriptions["sub_2"]["status"] = "canceled"

    assert (await deliver(client, completed())).status_code == 200

    assert await accounts(session) == []
    assert mailbox.sent == []
    assert "sub_2 ended before it reached an account" in caplog.text


async def test_a_mail_that_cannot_be_sent_does_not_undo_the_purchase(
    client, session, stripe, monkeypatch, mailbox
):
    async def refuse(envelope):
        raise httpx.ConnectError("the mail provider is unreachable")

    monkeypatch.setattr(mailbox, "send", refuse)

    assert (await deliver(client, completed())).status_code == 200

    assert len(await accounts(session)) == 1
    assert await session.scalar(select(func.count()).select_from(StripeEvent)) == 1


async def test_a_checkout_that_sold_no_subscription_is_ignored(client, session, stripe, mailbox):
    r = await deliver(client, completed(mode="payment", subscription=None))

    assert r.status_code == 200
    assert await accounts(session) == []
    assert mailbox.sent == []
