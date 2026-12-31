"""The mails billing sends: the five a completed Checkout can end in (SB-6, SB-8, SB-9), each a
value the webhook makes inside its transaction and sends after the commit, and the renewal notice
(SB-23)."""

import logging
from dataclasses import dataclass
from datetime import datetime
from email.utils import parseaddr
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from upmovies.app.models import User
from upmovies.app.services import reset_service
from upmovies.app.services.account_service import login_url
from upmovies.billing.gateway import BillingConfigurationError
from upmovies.billing.models import Subscription
from upmovies.config import Settings
from upmovies.mail import MailConfigurationError, Mailer, MailError, MissingCredentialError
from upmovies.mail.dates import day_heading

logger = logging.getLogger(__name__)

# Names of templates under `mail/templates/`. The welcome mail's is `reset_service.SET_PASSWORD`.
ACTIVE = "subscription_active"
DUPLICATE = "subscription_duplicate"
TRIAL_USED = "subscription_trial_used"
US_ONLY = "subscription_us_only"
RENEWAL = "subscription_renewal"

# The clock a charge's day is told by. We sell in the US only, and a renewal in the evening there
# is on the next day in UTC: that date, given as the last day to cancel, would be a day too late.
RENEWAL_ZONE = ZoneInfo("America/New_York")

# What each plan is charged for, by the plan's name in the mirror.
PERIOD = {"monthly": "month", "annual": "year"}


@dataclass(frozen=True, slots=True)
class BillingMail:
    to: str
    template: str
    context: dict[str, Any]


def welcome(
    user: User, subscription: Subscription, *, token: str, settings: Settings
) -> BillingMail:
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
            "support_url": _support_url(settings),
            **_purchase_confirmation(subscription, settings),
        },
    )


def active(user: User, subscription: Subscription, *, settings: Settings) -> BillingMail:
    """For an account that existed before the purchase."""
    return BillingMail(
        user.email,
        ACTIVE,
        {**_account_context(user, settings), **_purchase_confirmation(subscription, settings)},
    )


def duplicate(user: User, *, refunded: bool, settings: Settings) -> BillingMail:
    """For an account whose own subscription still runs, so the new one was cancelled."""
    return BillingMail(
        user.email, DUPLICATE, {**_account_context(user, settings), "refunded": refunded}
    )


def trial_used(user: User, *, trial_days: int, settings: Settings) -> BillingMail:
    """For an account whose subscription has ended, so a purchase that would have started a second
    trial was cancelled (SB-4). A trial charges nothing, so there is no refund to tell of.

    The sign-in link goes on to `/subscribe`, which offers a signed-in account no trial."""
    return BillingMail(
        user.email,
        TRIAL_USED,
        {
            **_account_context(user, settings),
            "login_url": f"{login_url(settings)}?next=%2Fsubscribe",
            "trial_days": trial_days,
        },
    )


def us_only(to: str, *, refunded: bool, settings: Settings) -> BillingMail:
    """For a buyer outside the US, who may have no account: it goes to the Checkout address."""
    return BillingMail(
        to,
        US_ONLY,
        {
            "product_name": settings.product_name,
            "support_url": _support_url(settings),
            "refunded": refunded,
        },
    )


def renewal(user: User, subscription: Subscription, *, settings: Settings) -> BillingMail:
    """The notice before a renewal (SB-23). State laws set what it says, so one that would leave
    something out raises instead: `BillingConfigurationError` without `SUPPORT_EMAIL`, and
    `ValueError` for a subscription whose price was never read."""
    if not settings.support_email:
        raise BillingConfigurationError("SUPPORT_EMAIL is unset, and a renewal notice names it")
    renews_at = subscription.current_period_end.astimezone(RENEWAL_ZONE)
    return BillingMail(
        user.email,
        RENEWAL,
        {
            "display_name": user.display_name,
            "product_name": settings.product_name,
            "renewal_date": day_heading(renews_at.date()),
            "renewal_time": _clock_time(renews_at),
            **_terms_of_sale(subscription, settings),
            # The setting may be in the `Name <a@b.c>` form.
            "support_email": parseaddr(settings.support_email)[1],
            "support_url": _support_url(settings),
        },
    )


def _purchase_confirmation(subscription: Subscription, settings: Settings) -> dict[str, Any]:
    """The purchase confirmation's context (NEU-3440), for `templates/_subscription_summary.*`.

    The law sets what it says, as for `renewal`, so a subscription without a price, or in a
    trial with no end, raises `ValueError`. The webhook then answers 500 and Stripe retries.
    Whether there is a trial is what Stripe says, not how the Checkout was opened."""
    context = {
        **_terms_of_sale(subscription, settings),
        "plan_name": subscription.plan.capitalize(),
        "trial": subscription.status == "trialing",
    }
    if not context["trial"]:
        next_charge = subscription.current_period_end.astimezone(RENEWAL_ZONE)
        return {**context, "next_charge_date": day_heading(next_charge.date())}
    if subscription.trial_end is None:
        raise ValueError(f"subscription {subscription.stripe_subscription_id} has no trial end")
    first_charge = subscription.trial_end.astimezone(RENEWAL_ZONE)
    return {
        **context,
        "first_charge_date": day_heading(first_charge.date()),
        "first_charge_time": _clock_time(first_charge),
    }


def _terms_of_sale(subscription: Subscription, settings: Settings) -> dict[str, Any]:
    """What it costs and how often, where to cancel it, and the terms. `ValueError` for a
    subscription whose price was never read."""
    if subscription.unit_amount is None:
        raise ValueError(f"subscription {subscription.stripe_subscription_id} has no price")
    site = settings.public_base_url.rstrip("/")
    return {
        "amount": f"${subscription.unit_amount / 100:.2f}",
        "period": PERIOD[subscription.plan],
        "settings_url": f"{site}/me/settings",
        "terms_url": f"{site}/terms",
    }


def _clock_time(at: datetime) -> str:
    """ "3:05 PM", whatever the process's locale."""
    return f"{at.hour % 12 or 12}:{at.minute:02d} {'AM' if at.hour < 12 else 'PM'}"


def _account_context(user: User, settings: Settings) -> dict[str, Any]:
    return {
        "display_name": user.display_name,
        "product_name": settings.product_name,
        "login_url": login_url(settings),
        # The buyer may not have known they had an account.
        "forgot_url": _forgot_url(settings),
        "support_url": _support_url(settings),
    }


def _forgot_url(settings: Settings) -> str:
    """The frontend's `/forgot`, which mails a reset link."""
    return f"{settings.public_base_url.rstrip('/')}/forgot"


def _support_url(settings: Settings) -> str:
    """The frontend's `/support`. Every billing mail links it."""
    return f"{settings.public_base_url.rstrip('/')}/support"


async def deliver(mailer: Mailer, mail: BillingMail, *, settings: Settings) -> None:
    """Send `mail`, with the support address as its reply-to when there is one."""
    await mailer.send(
        to=mail.to,
        template=mail.template,
        context=mail.context,
        reply_to=settings.support_email or None,
    )


async def send(mailer: Mailer, mail: BillingMail, *, event_id: str, settings: Settings) -> None:
    """`deliver`, for the webhook.

    A failure is logged as an error and not raised, as `reset_service.send` does: the purchase
    is settled and committed, and Stripe's retry of the event would do nothing. A buyer whose
    welcome mail was lost can still get in through "forgot password"."""
    try:
        await deliver(mailer, mail, settings=settings)
    except (MailError, MailConfigurationError, MissingCredentialError, httpx.HTTPError):
        logger.exception("mail %r for stripe event %s could not be sent", mail.template, event_id)
