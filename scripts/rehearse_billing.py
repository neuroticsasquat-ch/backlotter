"""The two steps of the billing test run that the site cannot do itself (NEU-3418). The run, and
when to use each of these, is `docs/deploy/billing.md` §4.

- `checkout`: open a Checkout session and print its URL. The test run is done in production with
  `BILLING_ENABLED=false`, so that no visitor is sold a test subscription, and the route answers
  404 then. This calls what the route calls, so the page and the session are the real ones.
- `renewal-notice`: send an account's renewal notice as if today were its day. The test clock moves
  Stripe's time and not ours: a renewal it has moved to is weeks ahead of the real date, and the
  purge job finds no notice due. This runs the job's own pass with the date moved.

Both refuse any key that is not a test one. The mail is real and goes to the account's address.

    python scripts/rehearse_billing.py checkout monthly
    python scripts/rehearse_billing.py checkout monthly --email support+clock-b@backlotter.com
    python scripts/rehearse_billing.py renewal-notice --email support+clock-a@backlotter.com
"""

import argparse
import asyncio
import logging
from datetime import timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.repos import user_repo
from upmovies.billing import billing_service, subscription_repo
from upmovies.billing.billing_mail import RENEWAL_ZONE
from upmovies.billing.gateway import Plan, StripeGateway
from upmovies.billing.renewal_notice import (
    RenewalNoticeResult,
    renewal_notice_detail,
    run_renewal_notice_pass,
)
from upmovies.config import Settings, get_settings, secret_value
from upmovies.db import SessionLocal
from upmovies.ingest.sweep.seeds import SessionFactory
from upmovies.mail import Mailer, MailGateway

# A sandbox's keys start as test mode's do.
_TEST_KEY_PREFIXES = ("sk_test_", "rk_test_")


class RehearsalError(RuntimeError):
    """The step cannot be done as asked. The message is for the operator."""


def _require_test_key(settings: Settings) -> None:
    if not (secret_value(settings.stripe_secret_key) or "").startswith(_TEST_KEY_PREFIXES):
        raise RehearsalError("STRIPE_SECRET_KEY is not a test key: this is for the test run only")


async def open_checkout(
    session: AsyncSession, *, plan: Plan, email: str | None, settings: Settings
) -> str:
    """The URL of a Checkout session for `plan`: a visitor's, or with `email` the one that account
    would get signed in."""
    _require_test_key(settings)
    user = None
    if email is not None:
        user = await user_repo.get_by_email(session, email)
        if user is None:
            raise RehearsalError(f"no account has the address {email}")
    async with StripeGateway(settings) as stripe:
        return await billing_service.open_checkout(
            session, stripe=stripe, user=user, plan=plan, settings=settings
        )


async def send_renewal_notice(
    session_factory: SessionFactory, *, email: str, mailer: Mailer, settings: Settings
) -> RenewalNoticeResult:
    """Run the renewal-notice pass on the day this account's next notice is due.

    The pass reads every subscription, so another test account due by that day is mailed too."""
    _require_test_key(settings)
    async with session_factory() as session:
        user = await user_repo.get_by_email(session, email)
        mirror = await subscription_repo.get_by_user_id(session, user.id) if user else None
    if mirror is None:
        raise RehearsalError(f"no subscription on an account with the address {email}")
    days = (
        settings.renewal_notice_days_annual
        if mirror.plan == "annual"
        else settings.renewal_notice_days_monthly
    )
    return await run_renewal_notice_pass(
        session_factory=session_factory,
        # No run is opened: a row left `running` would refuse the worker's deploys.
        run_id=uuid4(),
        mailer=mailer,
        settings=settings,
        failure_threshold=settings.ingest_consecutive_failure_threshold,
        # On New York's calendar, which is the one the pass counts days on.
        now=mirror.current_period_end.astimezone(RENEWAL_ZONE) - timedelta(days=days),
    )


async def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    checkout = commands.add_parser("checkout", help="print a Checkout URL")
    checkout.add_argument("plan", choices=["monthly", "annual"])
    checkout.add_argument("--email", help="buy as this account, signed in (default: a visitor)")
    notice = commands.add_parser("renewal-notice", help="send an account's renewal notice")
    notice.add_argument("--email", required=True)
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        if args.command == "checkout":
            async with SessionLocal() as session:
                print(
                    await open_checkout(
                        session, plan=args.plan, email=args.email, settings=settings
                    )
                )
        else:
            async with MailGateway(settings) as mailer:
                result = await send_renewal_notice(
                    SessionLocal, email=args.email, mailer=mailer, settings=settings
                )
            print(renewal_notice_detail(result))
    except RehearsalError as err:
        raise SystemExit(str(err)) from None


if __name__ == "__main__":
    asyncio.run(main())
