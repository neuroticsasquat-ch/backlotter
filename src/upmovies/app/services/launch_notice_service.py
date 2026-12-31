"""The launch notice: the one mail the waitlist is owed, saying that subscriptions are open (WL-1,
SB-17, NEU-3407). An admin sends it from `/admin/waitlist`.

**One entry, one transaction, one mail.** `launch_notice_sent_at` is set after the entry's mail
went and committed before the next entry is tried, so a second press mails only what the first did
not. The entry's row is locked while its mail is sent, so two presses at once do not both send it.
A send that may have gone out though it failed, or whose commit was lost, is tried again with the
same idempotency key, so the provider delivers it once if that is within its 24 hours.

**Two kinds of entry get no mail.** An account pending deletion is delivered nothing (ADR-0030) and
its entry is left unmarked, since a restored account is still owed the notice. An entitled account
has nothing to buy, so its entry is marked as dealt with.

The entries themselves go with the daily purge, within 30 days of the first notice (WL-15,
`purge_service`).
"""

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.deletion import is_pending_deletion
from upmovies.app.entitlements import is_entitled
from upmovies.app.models import User, WaitlistEntry
from upmovies.app.repos import waitlist_repo
from upmovies.app.services.digest_sender import unsubscribe_headers
from upmovies.config import Settings
from upmovies.mail import (
    Envelope,
    MailConfigurationError,
    Mailer,
    MailError,
    MissingCredentialError,
)
from upmovies.mail.templates import render

logger = logging.getLogger(__name__)

TEMPLATE = "launch_notice"

GIVE_UP_AFTER = 3
"""Failed mails in a row that mean the provider is down. Low, because an admin is waiting and each
one has already been retried."""

_THIS_MAIL_REFUSED = frozenset({400, 409, 422})
"""Answers about one mail, such as an address the provider will not send to. They do not count
towards giving up: every press tries the oldest entries first, so a few such addresses together
would keep everyone after them from ever being mailed."""


@dataclass
class LaunchNoticeResult:
    """What one press did. An entry an earlier press dealt with is in none of the counts."""

    sent: int = 0
    skipped: int = 0
    """Not mailed on purpose: the account is pending deletion, or entitled."""
    failed: int = 0
    """Still owed the mail: it failed, or was not tried after `GIVE_UP_AFTER` failures in a row.
    Another press tries them again."""


async def send_launch_notices(
    db: AsyncSession, *, mailer: Mailer, settings: Settings, sent_by: UUID
) -> LaunchNoticeResult:
    """Send the launch notice to every entry not yet dealt with, committing after each."""
    result = LaunchNoticeResult()
    entry_ids = await waitlist_repo.list_unnotified_ids(db)
    await db.rollback()  # do not hold the listing's transaction open under the first mail
    consecutive_failures = 0
    for index, entry_id in enumerate(entry_ids):
        try:
            await _notify(db, entry_id, mailer=mailer, settings=settings, result=result)
        except (
            MailError,
            MailConfigurationError,
            MissingCredentialError,
            httpx.HTTPError,
        ) as exc:
            await db.rollback()
            logger.exception("the launch notice for waitlist entry_id=%s failed", entry_id)
            result.failed += 1
            if _is_about_this_mail(exc):
                consecutive_failures = 0
                continue
            consecutive_failures += 1
            if consecutive_failures == GIVE_UP_AFTER:
                result.failed += len(entry_ids) - index - 1
                break
        else:
            consecutive_failures = 0
    logger.info(
        "launch notice sent by admin_id=%s: %d sent, %d skipped, %d failed",
        sent_by,
        result.sent,
        result.skipped,
        result.failed,
    )
    return result


def _is_about_this_mail(exc: Exception) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in _THIS_MAIL_REFUSED


async def _notify(
    db: AsyncSession,
    entry_id: UUID,
    *,
    mailer: Mailer,
    settings: Settings,
    result: LaunchNoticeResult,
) -> None:
    """Deal with one entry and count it in `result`. Does nothing if it was removed, or dealt with
    by another press, since it was listed."""
    entry = await waitlist_repo.lock_unnotified(db, entry_id=entry_id)
    if entry is None:
        await db.rollback()
        return
    user = None
    if entry.user_id is not None:
        user = await db.get_one(User, entry.user_id, populate_existing=True)
        if is_pending_deletion(user):
            await db.rollback()
            result.skipped += 1
            return
    if user is not None and is_entitled(user):
        result.skipped += 1
    else:
        await mailer.deliver(_envelope(entry, user, settings=settings))
        result.sent += 1
    entry.launch_notice_sent_at = datetime.now(UTC)
    await db.commit()


def _envelope(entry: WaitlistEntry, user: User | None, *, settings: Settings) -> Envelope:
    """The entry's mail. A held entry's goes to the account's current address (WL-7)."""
    to = entry.email if user is None else user.email
    assert to is not None  # ck_waitlist_entry_one_holder
    # On the API's origin, because a mailbox provider POSTs to it directly (WL-13).
    remove_url = f"{settings.api_base_url.rstrip('/')}/waitlist/remove/{entry.remove_token}"
    envelope = render(
        TEMPLATE,
        {
            "display_name": None if user is None else user.display_name,
            "product_name": settings.product_name,
            "subscribe_url": f"{settings.public_base_url.rstrip('/')}/subscribe",
            "remove_url": remove_url,
        },
        sender=settings.mail_from,
        to=to,
        reply_to=settings.support_email or settings.mail_reply_to or None,
    )
    return replace(
        envelope,
        headers=unsubscribe_headers(remove_url),
        idempotency_key=f"launch-notice/{entry.id}",
    )
