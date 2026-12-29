"""The renewal notices (SB-20 to SB-23, NEU-3420): our own mail before a subscription renews.

A step of the `purge` job, after the reconcile, so the dates and the price it reads from the mirror
are the ones Stripe gave minutes ago. It makes no Stripe call.

**When a notice is due** is counted in calendar days in New York, not in hours: the job runs once a
day, and a renewal at 3 PM is 30 days away on the whole of the 30th day before it.

- Annual: `RENEWAL_NOTICE_DAYS_ANNUAL` (30) days before. The states' windows meet on that one day,
  so a notice found due later than that goes out and **fails the run** (SB-21).
- Monthly: `RENEWAL_NOTICE_DAYS_MONTHLY` (7) days before, except once a year: the renewal that takes
  the subscription past another twelve months gets its notice at the annual distance instead
  (SB-22). That one is never called late. A month can be as short as 28 days, so the period may
  begin with fewer than 30 left, and Colorado, whose rule it is, asks for 25.

`renewal_notice_for` holds the period end last notified, so a renewal has one notice whichever of
those it was. One subscription, one transaction, committed after its mail went. A crash between
the two sends the notice again the next day, which is the better way to be wrong.
"""

import logging
from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from upmovies.app.deletion import is_pending_deletion
from upmovies.app.models import User
from upmovies.billing import billing_mail, billing_service, subscription_repo
from upmovies.billing.billing_mail import RENEWAL_ZONE
from upmovies.billing.models import Subscription
from upmovies.config import Settings
from upmovies.ingest.sweep.phase import AbortGuard, Heartbeat, owned_session
from upmovies.ingest.sweep.seeds import SessionFactory
from upmovies.mail import Mailer

log = logging.getLogger(__name__)


@dataclass
class RenewalNoticeResult:
    """What one pass sent. `late` and `failures` fail the run."""

    sent: int = 0
    late: int = 0
    """Those of `sent` that were for an annual renewal and went after their day."""
    failures: int = 0
    abort_error: str | None = None

    @property
    def error(self) -> str | None:
        """The run's `error`, or None when every notice due went out on its day."""
        reasons = []
        if self.late:
            reasons.append(f"{self.late} annual renewal notice(s) went out late")
        if self.failures:
            reasons.append(f"{self.failures} renewal notice(s) could not be sent")
        if self.abort_error is not None:
            reasons.append(self.abort_error)
        return "; ".join(reasons) or None


async def run_renewal_notice_pass(
    *,
    session_factory: SessionFactory,
    run_id: UUID,
    mailer: Mailer,
    settings: Settings,
    failure_threshold: int,
    now: datetime | None = None,
) -> RenewalNoticeResult:
    """Send every notice due at `now` (default: the moment the pass starts).

    Aborts after `failure_threshold` consecutive failures, which are then an outage at the mail
    provider. Does not finalize the run, whose status belongs to whoever opened it.
    """
    now = now or datetime.now(UTC)
    result = RenewalNoticeResult()
    heartbeat = Heartbeat(session_factory, run_id)
    guard = AbortGuard(session_factory, run_id, failure_threshold)

    # Wider than the longest notice, because `_days_left_if_due` counts days and not hours.
    furthest = max(settings.renewal_notice_days_annual, settings.renewal_notice_days_monthly) + 2
    async with owned_session(session_factory) as s:
        due = [
            subscription.id
            for subscription, user in await subscription_repo.list_with_period_ending(
                s, after=now, until=now + timedelta(days=furthest)
            )
            if _days_left_if_due(subscription, user, now=now, settings=settings) is not None
        ]

    for index, subscription_id in enumerate(due):
        await heartbeat.tick()
        try:
            await _notify(
                session_factory,
                subscription_id,
                mailer=mailer,
                settings=settings,
                now=now,
                result=result,
            )
        except Exception:
            log.exception("the renewal notice for subscription row %s failed", subscription_id)
            result.failures += 1
            if await guard.failed():
                result.abort_error = (
                    f"renewal notices aborted after {guard.consecutive} consecutive failures, "
                    f"{len(due) - index - 1} not tried"
                )
                break
            continue
        guard.succeeded()

    log.info(renewal_notice_detail(result))
    return result


async def _notify(
    session_factory: SessionFactory,
    subscription_id: UUID,
    *,
    mailer: Mailer,
    settings: Settings,
    now: datetime,
    result: RenewalNoticeResult,
) -> None:
    """Send one subscription's notice, record it, and count it in `result`. Does nothing if it
    stopped being due since it was listed: cancelled, say."""
    async with owned_session(session_factory) as s:
        subscription = await s.get_one(Subscription, subscription_id)
        user = await billing_service.lock_account(s, subscription)
        days_left = _days_left_if_due(subscription, user, now=now, settings=settings)
        if days_left is None:
            return
        late = subscription.plan == "annual" and days_left < settings.renewal_notice_days_annual
        if late:
            log.warning(
                "subscription %s renews in %d days and is only now being notified",
                subscription.stripe_subscription_id,
                days_left,
            )
        mail = billing_mail.renewal(user, subscription, settings=settings)
        await billing_mail.deliver(mailer, mail, settings=settings)
        subscription.renewal_notice_for = subscription.current_period_end
        subscription.updated_at = datetime.now(UTC)
        await s.commit()
    result.sent += 1
    result.late += late


def _days_left_if_due(
    subscription: Subscription, user: User, *, now: datetime, settings: Settings
) -> int | None:
    """How many days away the renewal is, if its notice is due and has not been sent."""
    renews_at = subscription.current_period_end
    if (
        subscription.status != "active"
        or subscription.cancel_at_period_end
        or is_pending_deletion(user)
        or renews_at <= now
        or renews_at == subscription.renewal_notice_for
    ):
        return None
    days_left = (_day(renews_at) - _day(now)).days
    return days_left if days_left <= _notice_days(subscription, settings) else None


def _notice_days(subscription: Subscription, settings: Settings) -> int:
    if subscription.plan == "annual" or _passes_twelve_months(subscription):
        return settings.renewal_notice_days_annual
    return settings.renewal_notice_days_monthly


def _passes_twelve_months(subscription: Subscription) -> bool:
    """Whether a monthly subscription's next renewal is the one that extends it beyond another
    twelve months since it began (C.R.S. 6-1-732(4)(b)): an anniversary of its start falls in the
    month being renewed for, that month's first day included.

    So the twelfth renewal for one that was charged from its first day, and the one before it
    after a trial, whose days count too.

    In UTC, as Stripe counts months. By New York's dates a renewal can land a day after the
    anniversary it falls on, when the clocks have changed between the two."""
    if subscription.started_at is None:
        return False
    started = subscription.started_at.astimezone(UTC).date()
    renews = subscription.current_period_end.astimezone(UTC).date()
    ends = _months_after(renews, 1)
    if renews.day == _last_day(renews.year, renews.month):
        # It may be billed on a later day than this short month has, and the mirror does not say.
        # A notice at 30 days that was not needed does no harm, and a missing one does.
        ends = ends.replace(day=_last_day(ends.year, ends.month))
    # The month can run into the next year.
    years = (renews.year - started.year, ends.year - started.year)
    return any(y > 0 and renews <= _months_after(started, 12 * y) < ends for y in years)


def _day(at: datetime) -> date:
    return at.astimezone(RENEWAL_ZONE).date()


def _months_after(day: date, months: int) -> date:
    """The same day of a later month, or that month's last when it is shorter, as Stripe bills."""
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, _last_day(year, month)))


def _last_day(year: int, month: int) -> int:
    return monthrange(year, month)[1]


def renewal_notice_detail(result: RenewalNoticeResult) -> str:
    """The notices' part of the run's `ingest_run.detail` line."""
    return f"renewal notices: {result.sent} sent, {result.late} late, {result.failures} failed"
