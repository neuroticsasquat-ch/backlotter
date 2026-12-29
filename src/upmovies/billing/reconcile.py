"""The reconcile (SB-18, NEU-3413): a daily check of the subscription mirror against Stripe.

The webhook keeps the mirror current. An event that is never delivered (Stripe gives up after three
days), or that a handler drops, leaves it wrong, and with it somebody's access. This is a step of
the `purge` job, after the account purge: it reads from Stripe every subscription the mirror holds
as not ended and applies it with the webhook's own function.

**A repair fails the run.** It stands, and the failure is the alert: repaired silently, a handler
that drops events every day would go unnoticed. What counts is a changed `entitled_until`. A
correction that moves nobody's access is written and is not reported.

One subscription, one transaction, so one that fails takes no other with it. A subscription the
mirror has never held is not looked for.
"""

import logging
from dataclasses import dataclass
from uuid import UUID

from upmovies.billing import billing_service
from upmovies.billing.gateway import StripeError, StripeGateway
from upmovies.ingest.sweep.phase import AbortGuard, Heartbeat, owned_session
from upmovies.ingest.sweep.seeds import SessionFactory

log = logging.getLogger(__name__)


@dataclass
class ReconcileResult:
    """What one reconcile found. Anything but `checked` fails the run."""

    checked: int = 0
    """Subscriptions read from Stripe and applied, whether or not that changed anything."""
    repaired: int = 0
    """Those of them whose account's `entitled_until` changed."""
    failures: int = 0
    abort_error: str | None = None

    @property
    def error(self) -> str | None:
        """The run's `error`, or None when the mirror agreed with Stripe throughout."""
        reasons = []
        if self.repaired:
            reasons.append(
                f"reconcile changed the access of {self.repaired} account(s) to match Stripe"
            )
        if self.failures:
            reasons.append(f"{self.failures} subscription(s) could not be reconciled")
        if self.abort_error is not None:
            reasons.append(self.abort_error)
        return "; ".join(reasons) or None


async def run_reconcile_pass(
    *,
    session_factory: SessionFactory,
    run_id: UUID,
    stripe: StripeGateway,
    grace_days: int,
    failure_threshold: int,
) -> ReconcileResult:
    """Reconcile every subscription the mirror holds as not ended.

    Aborts after `failure_threshold` consecutive failures: they are then an outage at Stripe, and
    each call can take half a minute to fail, retries included. A subscription Stripe does not
    know is a failure and no sign of an outage, so any number of those stop nothing. Does not
    finalize the run, whose status belongs to whoever opened it.
    """
    result = ReconcileResult()
    heartbeat = Heartbeat(session_factory, run_id)
    guard = AbortGuard(session_factory, run_id, failure_threshold)

    async with owned_session(session_factory) as s:
        subscription_ids = await billing_service.list_not_ended(s)

    for subscription_id in subscription_ids:
        await heartbeat.tick()
        try:
            async with owned_session(session_factory) as s:
                repaired = await billing_service.reconcile_subscription(
                    s, stripe=stripe, subscription_id=subscription_id, grace_days=grace_days
                )
                await s.commit()
        except Exception as err:
            log.exception("reconciling subscription %s failed", subscription_id)
            result.failures += 1
            at_threshold = await guard.failed()
            if isinstance(err, StripeError) and err.http_status == 404:
                guard.succeeded()
            elif at_threshold:
                left = len(subscription_ids) - result.checked - result.failures
                result.abort_error = (
                    f"reconcile aborted after {guard.consecutive} consecutive failures, "
                    f"{left} not checked"
                )
                break
            continue
        guard.succeeded()
        result.checked += 1
        result.repaired += repaired

    log.info(reconcile_detail(result))
    return result


def reconcile_detail(result: ReconcileResult) -> str:
    """The reconcile's part of the run's `ingest_run.detail` line."""
    return (
        f"reconcile: {result.checked} checked, {result.repaired} repaired, {result.failures} failed"
    )
