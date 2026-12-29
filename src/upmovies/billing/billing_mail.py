"""The mails a completed Checkout sends (SB-6, SB-8, SB-9): one of four, each a value the
webhook makes inside its transaction and sends after the commit."""

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from upmovies.app.models import User
from upmovies.app.services import reset_service
from upmovies.app.services.account_service import login_url
from upmovies.config import Settings
from upmovies.mail import MailConfigurationError, Mailer, MailError, MissingCredentialError

logger = logging.getLogger(__name__)

# Names of templates under `mail/templates/`. The welcome mail's is `reset_service.SET_PASSWORD`.
ACTIVE = "subscription_active"
DUPLICATE = "subscription_duplicate"
US_ONLY = "subscription_us_only"


@dataclass(frozen=True, slots=True)
class BillingMail:
    to: str
    template: str
    context: dict[str, Any]


def welcome(user: User, *, token: str, settings: Settings) -> BillingMail:
    """For an account the purchase created: the link that sets its first password."""
    return BillingMail(
        user.email,
        reset_service.SET_PASSWORD,
        {
            "display_name": user.display_name,
            "product_name": settings.product_name,
            "set_password_url": reset_service.set_password_url(token, settings),
            "expires_in_days": reset_service.SET_PASSWORD_TTL_DAYS,
            "forgot_url": _forgot_url(settings),
        },
    )


def active(user: User, *, settings: Settings) -> BillingMail:
    """For an account that existed before the purchase."""
    return BillingMail(user.email, ACTIVE, _account_context(user, settings))


def duplicate(user: User, *, refunded: bool, settings: Settings) -> BillingMail:
    """For an account whose own subscription still runs, so the new one was cancelled."""
    return BillingMail(
        user.email, DUPLICATE, {**_account_context(user, settings), "refunded": refunded}
    )


def us_only(to: str, *, refunded: bool, settings: Settings) -> BillingMail:
    """For a buyer outside the US, who may have no account: it goes to the Checkout address."""
    return BillingMail(to, US_ONLY, {"product_name": settings.product_name, "refunded": refunded})


def _account_context(user: User, settings: Settings) -> dict[str, Any]:
    return {
        "display_name": user.display_name,
        "product_name": settings.product_name,
        "login_url": login_url(settings),
        # The buyer may not have known they had an account.
        "forgot_url": _forgot_url(settings),
    }


def _forgot_url(settings: Settings) -> str:
    """The frontend's `/forgot`, which mails a reset link."""
    return f"{settings.public_base_url.rstrip('/')}/forgot"


async def send(mailer: Mailer, mail: BillingMail, *, event_id: str, settings: Settings) -> None:
    """Send `mail`, with the support address as its reply-to when there is one.

    A failure is logged as an error and not raised, as `reset_service.send` does: the purchase
    is settled and committed, and Stripe's retry of the event would do nothing. A buyer whose
    welcome mail was lost can still get in through "forgot password"."""
    try:
        await mailer.send(
            to=mail.to,
            template=mail.template,
            context=mail.context,
            reply_to=settings.support_email or None,
        )
    except (MailError, MailConfigurationError, MissingCredentialError, httpx.HTTPError):
        logger.exception("mail %r for stripe event %s could not be sent", mail.template, event_id)
