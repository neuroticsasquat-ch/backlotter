"""The purge: remove every account whose pending deletion has run out, and every expired
session (AM-22, ADR-0030), and the waitlist once its launch notice is sent (WL-15).

`python -m upmovies.pipeline_run purge` runs this as its own daily job, with its own
deadman; Prefect starts it on the worker (NEU-2658). It is the only thing that removes an
account — no route does (ADR-0030: "purging is never done by a request") — and the only thing
that removes an expired session.

**One account, one transaction.** Each account is purged in its own session and committed on
its own: its `app.login_attempt` rows (keyed by email, so the cascade cannot reach them) and the
`app.user` row, whose cascade takes the follows, settings, imports, sessions, tokens and
delivery history. One account failing is logged and counted and the rest are still attempted;
there is no consecutive-failure abort, because an account left unpurged is the 30-day promise
broken for that reader, and most accounts need nothing from Stripe, whose outage is the one a run
of failures could mean.

**The Stripe customers go first** (SB-13), for an account that ever had a subscription: one for
each purchase it made (NEU-3443). An account with one that could not be deleted stays, and counts
as failed: with its row gone, nothing would remember which customers to delete. One already gone in
Stripe is not a failure, so the next run picks up after a delete that failed in between.

**A restore wins a race.** The delete re-checks the purge date (`user_repo.purge_if_due`), so
an owner who restores between this pass's selection and its delete keeps the account, and the
account is counted as neither purged nor failed. The row is locked before Stripe is called, so
such an account keeps its customers too.

**Expired sessions go after the accounts,** in one statement: `session_repo.get_active` already
refuses them, so this only stops their IP and user agent from outliving the session.

**The waitlist goes last,** all of it at once, counted from the earliest launch notice sent (SB-17,
NEU-3407). The privacy policy promises *within* 30 days of that mail and this runs once a day, so
it goes on the first run after 29 days: the next one would be past the thirtieth.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from upmovies.app.repos import login_attempt_repo, session_repo, user_repo, waitlist_repo
from upmovies.billing import billing_service
from upmovies.billing.gateway import StripeGateway
from upmovies.ingest.runs import record_progress
from upmovies.ingest.sweep.phase import Heartbeat, owned_session
from upmovies.ingest.sweep.seeds import SessionFactory

log = logging.getLogger(__name__)

PURGE_RUN_KIND = "purge"
"""This pass's own `ingest_run.kind`."""

WAITLIST_KEPT_AFTER_NOTICE = timedelta(days=29)
"""30 days, less the one that can pass between two runs."""


@dataclass
class PurgeResult:
    """What one purge pass removed."""

    accounts_purged: int = 0
    sessions_deleted: int = 0
    waitlist_entries_deleted: int = 0
    failures: int = 0
    """Accounts whose purge raised. Any at all fails the run, so the deadman goes red: each is
    an account kept past the date its owner was told."""

    @property
    def error(self) -> str | None:
        """The run's `error` when any account failed, else None."""
        if not self.failures:
            return None
        return f"{self.failures} account(s) failed to purge"


async def purge_account(
    session_factory: SessionFactory,
    *,
    user_id: UUID,
    email: str,
    now: datetime,
    stripe: StripeGateway | None,
) -> bool:
    """Purge one account in its own transaction: its Stripe customers, then the account and its
    cascade, and its sign-in attempts. False, with nothing done, when the account is no longer
    due."""
    async with owned_session(session_factory) as s:
        if not await user_repo.lock_if_due(s, user_id, now=now):
            await s.rollback()
            return False
        await billing_service.delete_customers(s, stripe=stripe, user_id=user_id)
        if not await user_repo.purge_if_due(s, user_id, now=now):
            await s.rollback()
            return False
        await login_attempt_repo.clear_for_email(s, email=email)
        await s.commit()
    return True


async def run_purge_pass(
    *,
    session_factory: SessionFactory,
    run_id: UUID,
    stripe: StripeGateway | None,
    now: datetime | None = None,
) -> PurgeResult:
    """Purge every account due at `now` (default: the moment the pass starts), then every
    session expired at `now`, then the waitlist if its time is up. Without `stripe`, an account
    that ever had a subscription fails.

    Contract with the other passes: one session per item so a failure never rolls back the
    others, `record_progress` against the run id, and **no** `finalize_run` — the status, error
    and detail line belong to whoever opened the run.
    """
    now = now or datetime.now(UTC)
    result = PurgeResult()
    heartbeat = Heartbeat(session_factory, run_id)

    async with owned_session(session_factory) as s:
        due = await user_repo.list_due_for_purge(s, now=now)
    log.info("purge: %d account(s) due at %s", len(due), now.isoformat())

    for user_id, email in due:
        await heartbeat.tick()
        try:
            purged = await purge_account(
                session_factory, user_id=user_id, email=email, now=now, stripe=stripe
            )
        except Exception:
            # One account's failure must not keep the others past their date.
            log.exception("purging account %s failed", user_id)
            result.failures += 1
            async with owned_session(session_factory) as s:
                await record_progress(s, run_id, failed_delta=1)
                await s.commit()
            continue
        if not purged:
            log.info("account %s was restored before it could be purged", user_id)
            continue
        result.accounts_purged += 1
        async with owned_session(session_factory) as s:
            await record_progress(s, run_id, processed_delta=1)
            await s.commit()

    async with owned_session(session_factory) as s:
        result.sessions_deleted = await session_repo.delete_expired(s, now=now)
        await s.commit()

    async with owned_session(session_factory) as s:
        result.waitlist_entries_deleted = await waitlist_repo.delete_all_if_notified_before(
            s, before=now - WAITLIST_KEPT_AFTER_NOTICE
        )
        await s.commit()

    log.info(purge_detail(result))
    return result


def purge_detail(result: PurgeResult) -> str:
    """The run's `ingest_run.detail` line. It names the waitlist only on the run that empties it."""
    waitlist = (
        f"{result.waitlist_entries_deleted} waitlist entries, "
        if result.waitlist_entries_deleted
        else ""
    )
    return (
        f"purge: {result.accounts_purged} accounts, {result.sessions_deleted} sessions, "
        f"{waitlist}{result.failures} failed"
    )
