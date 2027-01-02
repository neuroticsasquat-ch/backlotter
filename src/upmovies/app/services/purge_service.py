"""The purge: remove every account whose pending deletion has run out, every account that never
verified its address (FT-22), and every expired session (AM-22, ADR-0030), and the waitlist once
its launch notice is sent (WL-15).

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

**A restore wins a race.** The delete re-checks the purge date (`user_repo.purge_if`), so
an owner who restores between this pass's selection and its delete keeps the account, and the
account is counted as neither purged nor failed. The row is locked before Stripe is called, so
such an account keeps its customers too.

**The accounts never verified go second** (FT-22, NEU-3474), each as above, under
`never_verified_clause`, which is re-checked the same way: an account that verifies between the
selection and its delete is kept. Nobody is warned, since the address was never proved to be theirs.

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

from sqlalchemy import ColumnElement, and_, not_, select

from upmovies.app.deletion import due_for_purge_clause, not_pending_deletion_clause
from upmovies.app.entitlements import entitled_user_clause
from upmovies.app.models import User
from upmovies.app.repos import login_attempt_repo, session_repo, user_repo, waitlist_repo
from upmovies.app.verification import verified_user_clause
from upmovies.billing import billing_service
from upmovies.billing.gateway import StripeGateway
from upmovies.billing.models import Subscription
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
    """Accounts past their pending-deletion date."""
    unverified_purged: int = 0
    """Accounts that never verified their address."""
    sessions_deleted: int = 0
    waitlist_entries_deleted: int = 0
    failures: int = 0
    """Accounts whose purge raised. Any at all fails the run, so the deadman goes red: each is
    an account kept past the date its owner was told, or past the 30 days an unverified one has."""

    @property
    def error(self) -> str | None:
        """The run's `error` when any account failed, else None."""
        if not self.failures:
            return None
        return f"{self.failures} account(s) failed to purge"


def never_verified_clause(now: datetime, *, after_days: int) -> ColumnElement[bool]:
    """A predicate over `app.user` that keeps the accounts removed for never verifying their
    address (FT-22): created more than `after_days` before `now`, with no access, no subscription
    past or present, and not an admin's.

    An account pending deletion is left to its own date, the one its owner was told (ADR-0030)."""
    return and_(
        not_(verified_user_clause()),
        User.created_at < now - timedelta(days=after_days),
        not_(entitled_user_clause()),
        ~select(Subscription.id).where(Subscription.user_id == User.id).exists(),
        User.is_admin.is_(False),
        not_pending_deletion_clause(),
    )


async def purge_account(
    session_factory: SessionFactory,
    *,
    user_id: UUID,
    email: str,
    rule: ColumnElement[bool],
    stripe: StripeGateway | None,
) -> bool:
    """Purge one account in its own transaction: its Stripe customers, then the account and its
    cascade, and its sign-in attempts. False, with nothing done, when `rule`, the one it was
    selected by, no longer holds for it."""
    async with owned_session(session_factory) as s:
        if not await user_repo.lock_if(s, user_id, rule):
            await s.rollback()
            return False
        await billing_service.delete_customers(s, stripe=stripe, user_id=user_id)
        if not await user_repo.purge_if(s, user_id, rule):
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
    unverified_purge_days: int,
    now: datetime | None = None,
) -> PurgeResult:
    """Purge every account due at `now` (default: the moment the pass starts), then every one
    still unverified `unverified_purge_days` after it was created, then every session expired at
    `now`, then the waitlist if its time is up. Without `stripe`, an account that ever had a
    subscription fails.

    Contract with the other passes: one session per item so a failure never rolls back the
    others, `record_progress` against the run id, and **no** `finalize_run` — the status, error
    and detail line belong to whoever opened the run.
    """
    now = now or datetime.now(UTC)
    result = PurgeResult()
    heartbeat = Heartbeat(session_factory, run_id)

    async def purge_matching(what: str, rule: ColumnElement[bool]) -> int:
        """Purge each account `rule` selects, and return how many went."""
        async with owned_session(session_factory) as s:
            accounts = await user_repo.list_for_purge(s, rule)
        log.info("purge: %d %s account(s) at %s", len(accounts), what, now.isoformat())
        gone = 0
        for user_id, email in accounts:
            await heartbeat.tick()
            try:
                purged = await purge_account(
                    session_factory, user_id=user_id, email=email, rule=rule, stripe=stripe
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
                log.info("account %s was restored or verified before its purge", user_id)
                continue
            gone += 1
            async with owned_session(session_factory) as s:
                await record_progress(s, run_id, processed_delta=1)
                await s.commit()
        return gone

    result.accounts_purged = await purge_matching("due", due_for_purge_clause(now))
    result.unverified_purged = await purge_matching(
        "never verified", never_verified_clause(now, after_days=unverified_purge_days)
    )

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
        f"purge: {result.accounts_purged} accounts, "
        f"{result.unverified_purged} unverified accounts, {result.sessions_deleted} sessions, "
        f"{waitlist}{result.failures} failed"
    )
