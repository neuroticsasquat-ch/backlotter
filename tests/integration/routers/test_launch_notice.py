"""`POST /admin/waitlist/launch-notice` (NEU-3407, SB-17): each waitlist entry is mailed once that
subscriptions are open."""

import asyncio
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from upmovies.app import tokens
from upmovies.app.models import User, WaitlistEntry
from upmovies.app.services import launch_notice_service
from upmovies.config import get_settings
from upmovies.mail import Envelope, MailGateway, MessageId, NoopTransport
from upmovies.main import app

ROUTE = "/admin/waitlist/launch-notice"
JOINED = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def on_sale() -> Iterator[None]:
    settings = get_settings().model_copy(
        update={
            "billing_enabled": True,
            "api_base_url": "https://api.example.com",
            "public_base_url": "https://app.example.com",
            "support_email": "support@example.com",
        }
    )
    app.dependency_overrides[get_settings] = lambda: settings
    yield
    app.dependency_overrides.pop(get_settings, None)


@pytest.fixture
def join(session):
    """Put an address or an account on the waitlist, each a minute after the last."""
    joined = 0

    async def _join(holder: str | User) -> WaitlistEntry:
        nonlocal joined
        joined += 1
        entry = WaitlistEntry(
            email=holder if isinstance(holder, str) else None,
            user_id=None if isinstance(holder, str) else holder.id,
            remove_token=tokens.new_waitlist_remove_token(),
            created_at=JOINED + timedelta(minutes=joined),
        )
        session.add(entry)
        await session.commit()
        return entry

    return _join


async def _sent_at(session) -> dict[str, datetime | None]:
    """Every entry's `launch_notice_sent_at`, by its id."""
    rows = await session.execute(select(WaitlistEntry.id, WaitlistEntry.launch_notice_sent_at))
    return {str(id_): sent_at for id_, sent_at in rows}


class _RefusingTransport(NoopTransport):
    """Fails for the addresses in `refused`: with `status`, or as an outage without one."""

    def __init__(self, *refused: str, status: int | None = None) -> None:
        super().__init__()
        self.refused = set(refused)
        self.status = status
        self.tried: list[str] = []

    async def send(self, envelope: Envelope) -> MessageId:
        self.tried.append(envelope.to)
        if envelope.to in self.refused and self.status is not None:
            request = httpx.Request("POST", "https://api.resend.com/emails")
            httpx.Response(self.status, request=request).raise_for_status()
        if envelope.to in self.refused:
            raise httpx.ConnectError("refused")
        return await super().send(envelope)


def _mail_through(transport: NoopTransport) -> None:
    app.state.mailer = MailGateway(get_settings(), transport=transport)


# --- who may press it -----------------------------------------------------------------------


async def test_it_requires_a_session(client):
    assert (await client.post(ROUTE)).status_code == 401


async def test_it_is_forbidden_to_a_non_admin(authed_client, join, mailbox):
    await join("visitor@example.com")

    r = await authed_client.post(ROUTE)

    assert (r.status_code, r.json()["detail"]) == (403, "admin_required")
    assert mailbox.sent == []


async def test_it_requires_the_csrf_header(admin_authed_client, join, mailbox):
    await join("visitor@example.com")
    del admin_authed_client.headers["X-CSRF-Token"]

    r = await admin_authed_client.post(ROUTE)

    assert (r.status_code, r.json()["detail"]) == (403, "csrf_invalid")
    assert mailbox.sent == []


async def test_it_refuses_while_the_subscription_is_not_on_sale(admin_authed_client, join, mailbox):
    """SB-16: `/subscribe` is a 404 then, and the mail that links it cannot be recalled."""
    await join("visitor@example.com")
    app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={"billing_enabled": False}
    )

    r = await admin_authed_client.post(ROUTE)

    assert (r.status_code, r.json()["detail"]) == (404, "billing_disabled")
    assert mailbox.sent == []


# --- who is mailed --------------------------------------------------------------------------


async def test_two_presses_mail_each_entry_once(
    admin_authed_client, session, make_user, join, mailbox
):
    account = await make_user(email="old@example.com")
    await join("visitor@example.com")
    await join(account)
    account.email = "current@example.com"
    await session.commit()

    first = await admin_authed_client.post(ROUTE)
    second = await admin_authed_client.post(ROUTE)

    assert first.status_code == 200
    assert first.json() == {"sent": 2, "skipped": 0, "failed": 0}
    assert second.json() == {"sent": 0, "skipped": 0, "failed": 0}
    assert [m.to for m in mailbox.sent] == ["visitor@example.com", "current@example.com"]
    assert None not in (await _sent_at(session)).values()


async def test_two_presses_at_once_mail_each_entry_once(admin_authed_client, join):
    class _SlowTransport(NoopTransport):
        async def send(self, envelope: Envelope) -> MessageId:
            await asyncio.sleep(0.05)
            return await super().send(envelope)

    transport = _SlowTransport()
    _mail_through(transport)
    await join("one@example.com")
    await join("two@example.com")

    answers = await asyncio.gather(admin_authed_client.post(ROUTE), admin_authed_client.post(ROUTE))

    assert sorted(m.to for m in transport.sent) == ["one@example.com", "two@example.com"]
    assert sum(r.json()["sent"] for r in answers) == 2


async def test_an_account_pending_deletion_is_skipped_and_still_owed_the_notice(
    admin_authed_client, session, make_user, join, mailbox
):
    """Entitled as well, which must not mark it: it may be restored after that has ended."""
    leaving = await make_user(
        email="leaving@example.com",
        purge_after=datetime.now(UTC) + timedelta(days=3),
        entitled_until=datetime(2099, 1, 1, tzinfo=UTC),
    )
    entry = await join(leaving)

    answers = [(await admin_authed_client.post(ROUTE)).json() for _ in range(2)]

    assert answers == [{"sent": 0, "skipped": 1, "failed": 0}] * 2
    assert mailbox.sent == []
    assert await _sent_at(session) == {str(entry.id): None}


async def test_an_entitled_account_is_marked_without_a_mail(
    admin_authed_client, session, make_user, join, mailbox
):
    subscriber = await make_user(
        email="subscriber@example.com", entitled_until=datetime(2099, 1, 1, tzinfo=UTC)
    )
    await join(subscriber)

    first = await admin_authed_client.post(ROUTE)
    second = await admin_authed_client.post(ROUTE)

    assert first.json() == {"sent": 0, "skipped": 1, "failed": 0}
    assert second.json() == {"sent": 0, "skipped": 0, "failed": 0}
    assert mailbox.sent == []
    assert None not in (await _sent_at(session)).values()


async def test_an_account_whose_access_has_ended_is_mailed(
    admin_authed_client, make_user, join, mailbox
):
    lapsed = await make_user(
        email="lapsed@example.com", entitled_until=datetime.now(UTC) - timedelta(days=1)
    )
    await join(lapsed)

    await admin_authed_client.post(ROUTE)

    assert [m.to for m in mailbox.sent] == ["lapsed@example.com"]


# --- a mail that fails ----------------------------------------------------------------------


async def test_a_refused_mail_is_counted_and_only_it_is_sent_on_the_next_press(
    admin_authed_client, session, join, mailbox
):
    await join("one@example.com")
    refused = await join("refused@example.com")
    await join("three@example.com")
    _mail_through(_RefusingTransport("refused@example.com"))

    first = await admin_authed_client.post(ROUTE)
    unsent = [id_ for id_, sent_at in (await _sent_at(session)).items() if sent_at is None]
    app.state.mailer = MailGateway(get_settings(), transport=mailbox)
    second = await admin_authed_client.post(ROUTE)

    assert first.json() == {"sent": 2, "skipped": 0, "failed": 1}
    assert unsent == [str(refused.id)]
    assert second.json() == {"sent": 1, "skipped": 0, "failed": 0}
    assert [m.to for m in mailbox.sent] == ["refused@example.com"]
    assert mailbox.sent[0].idempotency_key == f"launch-notice/{refused.id}"


async def test_it_gives_up_when_the_mail_provider_is_down(admin_authed_client, join):
    """Each failed mail costs its retries, so the rest are left for the next press."""
    addresses = [f"v{n}@example.com" for n in range(launch_notice_service.GIVE_UP_AFTER + 2)]
    for address in addresses:
        await join(address)
    transport = _RefusingTransport(*addresses)
    _mail_through(transport)

    r = await admin_authed_client.post(ROUTE)

    assert r.json() == {"sent": 0, "skipped": 0, "failed": len(addresses)}
    assert transport.tried == addresses[: launch_notice_service.GIVE_UP_AFTER]


async def test_addresses_the_provider_refuses_do_not_keep_the_rest_from_being_mailed(
    admin_authed_client, join
):
    """They are first on every press, so giving up on them would strand everyone after them."""
    refused = [f"bad{n}@example.com" for n in range(launch_notice_service.GIVE_UP_AFTER)]
    for address in [*refused, "last@example.com"]:
        await join(address)
    transport = _RefusingTransport(*refused, status=422)
    _mail_through(transport)

    r = await admin_authed_client.post(ROUTE)

    assert r.json() == {"sent": 1, "skipped": 0, "failed": len(refused)}
    assert [m.to for m in transport.sent] == ["last@example.com"]


# --- what it says ---------------------------------------------------------------------------


async def test_the_mail_links_subscribe_and_its_remove_link_works(
    admin_authed_client, client, session, join, mailbox
):
    await join("visitor@example.com")
    kept = await join("other@example.com")

    await admin_authed_client.post(ROUTE)

    mail = mailbox.sent[0]
    header = re.fullmatch(
        r"<(https://api\.example\.com(/waitlist/remove/\S+))>", mail.headers["List-Unsubscribe"]
    )
    assert header is not None
    link, path = header.groups()
    assert mail.headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert mail.reply_to == "support@example.com"
    for part in (mail.text, mail.html):
        assert "https://app.example.com/subscribe" in part
        assert link in part

    r = await client.post(path, data={"List-Unsubscribe": "One-Click"})

    assert r.status_code == 204
    assert set(await _sent_at(session)) == {str(kept.id)}
