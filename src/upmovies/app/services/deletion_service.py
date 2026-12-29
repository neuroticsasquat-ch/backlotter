"""Asking for an account to be deleted (ADR-0030): its subscription ends in Stripe, the account goes
pending, and its address is told. The purge (`purge_service`) is what removes it.

Apart from `account_service` because it needs `billing_service`, which itself needs that one."""

import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.errors import InvalidCredentials
from upmovies.app.models import User
from upmovies.app.passwords import verify_password
from upmovies.app.repos import session_repo, user_repo
from upmovies.app.services import email_change_service
from upmovies.app.services.account_service import login_url
from upmovies.billing import billing_service
from upmovies.billing.billing_service import EndedSubscription
from upmovies.billing.gateway import StripeGateway
from upmovies.config import Settings
from upmovies.mail import (
    MailConfigurationError,
    Mailer,
    MailError,
    MessageId,
    MissingCredentialError,
)
from upmovies.mail.dates import day_heading

logger = logging.getLogger(__name__)

# The mail template the deletion notice is sent with (AM-19).
ACCOUNT_DELETION = "account_deletion"


def purge_date_label(purge_after: datetime) -> str:
    """The purge date as the notice states it: the day only, in UTC, spelled by
    `mail.dates.day_heading` ("Monday, December 14, 2026") as the digest spells it. No time of
    day, because the purge runs on a daily slot, not at the instant stored."""
    return day_heading(purge_after.astimezone(UTC).date())


async def send_deletion_notice(
    mailer: Mailer,
    *,
    user: User,
    purge_after: datetime,
    ended: EndedSubscription | None,
    settings: Settings,
) -> MessageId | None:
    """Tell the account's address that deletion was requested (AM-19), and what became of its
    subscription if the request `ended` one (SB-13). Returns the provider's id, or None if the
    send failed.

    A failure is logged, not raised, as `reset_service.send` does: the account is already
    pending by the time this runs, and failing the request would tell the caller it had not
    been, when it has. Sent whether or not the address is verified, as the reset mail is: the
    point of the mail is to reach whoever holds the inbox, so that a deletion they did not
    ask for can be undone within the grace period."""
    refunded = ended.refunded_cents if ended is not None else 0
    try:
        return await mailer.send(
            to=user.email,
            template=ACCOUNT_DELETION,
            context={
                "display_name": user.display_name,
                "product_name": settings.product_name,
                "purge_date": purge_date_label(purge_after),
                "login_url": login_url(settings),
                "subscription_ended": ended is not None,
                "refunded": f"${refunded / 100:.2f}" if refunded else None,
            },
        )
    except (MailError, MailConfigurationError, MissingCredentialError, httpx.HTTPError):
        logger.exception("account deletion mail could not be sent to user_id=%s", user.id)
        return None


async def request_deletion(
    db: AsyncSession,
    *,
    user: User,
    password: str,
    stripe: StripeGateway | None,
    mailer: Mailer,
    settings: Settings,
) -> datetime:
    """Verify the password, end the account's subscription (SB-13), then put the account pending
    deletion (AM-14, ADR-0030), and mail the account's address that it is (AM-19). Returns the
    instant after which it may be purged.

    Nothing the account owns is removed: the purge task does that, later. Every session is
    dropped, so the owner is signed out everywhere at once, and a pending email change is
    retired, so a link already in some inbox cannot move the address of an account its owner
    is leaving. Reset and verification tokens are left alone on purpose: a reader who has
    forgotten the password can still reset it, sign in and restore.

    The mail goes after the commit, so it never announces a deletion that was rolled back,
    and a failed send does not fail the request (`send_deletion_notice`).

    Raises InvalidCredentials if the password is wrong, having changed and sent nothing. Raises
    `StripeError` or `BillingConfigurationError` if the subscription could not be ended and
    refunded, having written nothing: an account must not go pending while it is still charged."""
    if not verify_password(password, user.password_hash):
        raise InvalidCredentials()

    ended = await billing_service.end_for_deletion(
        db, stripe=stripe, user=user, grace_days=settings.billing_grace_days
    )
    now = datetime.now(UTC)
    purge_after = now + timedelta(days=settings.account_deletion_grace_days)
    await user_repo.set_purge_after(db, user, purge_after)
    await session_repo.delete_all_for_user(db, user.id)
    await email_change_service.retire_pending(db, user_id=user.id, now=now)
    await db.commit()
    await send_deletion_notice(
        mailer, user=user, purge_after=purge_after, ended=ended, settings=settings
    )
    return purge_after
