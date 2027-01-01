"""The account's own copy of what the service records about it (AM-10 to AM-12, NEU-2603).

`build_export` reads every row an account owns, and the sign-in attempts against its address,
into one `AccountExport` document. Sessions are the live ones only, as CONTEXT.md's **Data
export** has it: an expired session is not a browser signed in, and the purge removes it within
a day anyway. **Read-only**: nothing here writes or commits, and in
particular a missing `user_settings` row stays missing (`settings` is null) rather than being
made the way `settings_service.get_or_create` makes it on the settings page's first read.

The document is built from Pydantic models so its shape is a thing a test can hold to, and so
that what it **never** carries (AM-12) is decided by which fields exist rather than by what a
serialiser remembers to drop: there is no field for `password_hash`, `session.id`,
`ical_token`, `unsubscribe_token`, `email_token.token`, `notification.error`, the CSRF token,
a waitlist entry's `remove_token` (WL-22) or any `tmdb_auth_request` row, so none can reach the
file.

Most queries are here rather than in the repos, as `digest_sender`'s are: each is a plain
"this account's rows of one table, oldest first", asked by nothing else, and a list function
per repo would be seven wrappers with this module as their only caller. Settings, follows, the
waitlist entry and the subscription go through their repos, because those already answer exactly
the question asked.
"""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.errors import InvalidCredentials
from upmovies.app.models import (
    EmailToken,
    ImportCandidate,
    ImportJob,
    Invite,
    LoginAttempt,
    Notification,
    Session,
    User,
)
from upmovies.app.passwords import verify_password
from upmovies.app.repos import follow_repo, user_settings_repo, waitlist_repo
from upmovies.billing import subscription_repo

SCHEMA_VERSION: Literal[1] = 1


class ExportAccount(BaseModel):
    id: UUID
    email: str
    display_name: str
    is_admin: bool
    created_at: datetime
    email_verified_at: datetime | None
    # The raw date and not the boolean the UI branches on (D-41): this file is the account's own
    # record (AM-11).
    entitled_until: datetime | None
    purge_after: datetime | None
    onboarded_at: datetime | None


class ExportSettings(BaseModel):
    digest_cadence: str
    created_at: datetime
    updated_at: datetime


class ExportFollow(BaseModel):
    entity_type: str
    entity_id: str
    # What the catalog calls the entity today; null when it no longer resolves.
    name: str | None
    source: str
    created_at: datetime
    # When the follow was made, or last made live: what decides which of a free account's
    # follows are live (FT-6). Added after `schema_version` 1 shipped; additive.
    live_at: datetime


class ExportImportCandidate(BaseModel):
    tmdb_id: int
    title: str
    selected: bool


class ExportImport(BaseModel):
    source: str
    status: str
    error: str | None
    tmdb_username: str | None
    rows_total: int
    rows_done: int
    follows_created: int
    unmatched: list[dict[str, Any]]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    candidates: list[ExportImportCandidate]


class ExportNotification(BaseModel):
    event_id: UUID
    kind: str
    channel: str
    status: str
    created_at: datetime
    sent_at: datetime | None


class ExportSession(BaseModel):
    # The session's `public_id` (AM-5), never the cookie value that is its primary key.
    id: UUID
    user_agent: str | None
    ip: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime


class ExportSignInAttempt(BaseModel):
    attempted_at: datetime
    ip: str | None


class ExportEmailRequest(BaseModel):
    purpose: str
    new_email: str | None
    created_at: datetime
    expires_at: datetime
    consumed_at: datetime | None


class ExportInvite(BaseModel):
    code: str
    consumed_at: datetime | None


class ExportWaitlist(BaseModel):
    """The account's held waitlist entry (WL-22): when it joined, and never its remove token."""

    joined_at: datetime


class ExportSubscription(BaseModel):
    """The account's subscription, ended or not (NEU-3441). Stripe's identifiers name records and
    open nothing, so they are not credentials (AM-12)."""

    plan: str
    status: str
    started_at: datetime | None
    trial_end: datetime | None
    current_period_end: datetime
    cancel_at_period_end: bool
    paid_until: datetime | None
    # What one paid period costs, in cents before tax.
    unit_amount: int | None
    stripe_customer_id: str
    # The customers its replaced and undone purchases made.
    other_stripe_customer_ids: list[str]
    stripe_subscription_id: str


class AccountExport(BaseModel):
    """The file `POST /me/export` answers with (AM-11)."""

    schema_version: Literal[1] = SCHEMA_VERSION
    exported_at: datetime
    account: ExportAccount
    settings: ExportSettings | None
    follows: list[ExportFollow]
    imports: list[ExportImport]
    notifications: list[ExportNotification]
    sessions: list[ExportSession]
    sign_in_attempts: list[ExportSignInAttempt]
    email_requests: list[ExportEmailRequest]
    invites: list[ExportInvite]
    # Null when the account is not on the waitlist. Added after `schema_version` 1 shipped;
    # additive, so the version stays.
    waitlist: ExportWaitlist | None
    # Null when the account has never had one. Additive too.
    subscription: ExportSubscription | None


def _ip(value: object) -> str | None:
    """asyncpg hands INET back as an `ipaddress` object."""
    return None if value is None else str(value)


async def export_account(db: AsyncSession, *, user: User, current_password: str) -> AccountExport:
    """Verify the password, then build the account's export (AM-10). Raises
    InvalidCredentials if the password is wrong. Writes nothing."""
    if not verify_password(current_password, user.password_hash):
        raise InvalidCredentials()
    return await build_export(db, user=user, now=datetime.now(UTC))


async def build_export(db: AsyncSession, *, user: User, now: datetime) -> AccountExport:
    """Everything the service records about `user`, oldest first within each section. `now`
    is the export's timestamp and the instant a session must outlive to be listed."""
    settings_row = await user_settings_repo.get(db, user_id=user.id)

    follows = sorted(
        await follow_repo.list_for_user(db, user.id),
        key=lambda f: (f.created_at, f.entity_type, f.entity_id),
    )
    labels = await follow_repo.entity_labels(db, ((f.entity_type, f.entity_id) for f in follows))

    jobs = list(
        (
            await db.scalars(
                select(ImportJob)
                .where(ImportJob.user_id == user.id)
                .order_by(ImportJob.created_at, ImportJob.id)
            )
        ).all()
    )
    candidates: dict[UUID, list[ExportImportCandidate]] = {job.id: [] for job in jobs}
    if jobs:
        for cand in await db.scalars(
            select(ImportCandidate)
            .where(ImportCandidate.job_id.in_(candidates))
            .order_by(ImportCandidate.job_id, ImportCandidate.title, ImportCandidate.tmdb_id)
        ):
            candidates[cand.job_id].append(
                ExportImportCandidate(
                    tmdb_id=cand.tmdb_id, title=cand.title, selected=cand.selected
                )
            )

    notifications = await db.scalars(
        select(Notification)
        .where(Notification.user_id == user.id)
        .order_by(Notification.created_at, Notification.id)
    )
    sessions = await db.scalars(
        select(Session)
        .where(Session.user_id == user.id, Session.expires_at > now)
        .order_by(Session.created_at, Session.public_id)
    )
    # Keyed by address rather than account, so the user cascade does not reach these rows;
    # `email` is citext, so an attempt typed in another case is the same address.
    attempts = await db.scalars(
        select(LoginAttempt)
        .where(LoginAttempt.email == user.email)
        .order_by(LoginAttempt.attempted_at, LoginAttempt.id)
    )
    email_tokens = await db.scalars(
        select(EmailToken)
        .where(EmailToken.user_id == user.id)
        .order_by(EmailToken.created_at, EmailToken.purpose)
    )
    invites = await db.scalars(
        select(Invite)
        .where(Invite.consumed_by_user_id == user.id)
        .order_by(Invite.consumed_at, Invite.code)
    )
    waitlist_entry = await waitlist_repo.get_held(db, user_id=user.id)
    subscription = await subscription_repo.get_by_user_id(db, user.id)

    return AccountExport(
        exported_at=now,
        account=ExportAccount(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            is_admin=user.is_admin,
            created_at=user.created_at,
            email_verified_at=user.email_verified_at,
            entitled_until=user.entitled_until,
            purge_after=user.purge_after,
            onboarded_at=user.onboarded_at,
        ),
        settings=(
            None
            if settings_row is None
            else ExportSettings(
                digest_cadence=settings_row.digest_cadence,
                created_at=settings_row.created_at,
                updated_at=settings_row.updated_at,
            )
        ),
        follows=[
            ExportFollow(
                entity_type=f.entity_type,
                entity_id=f.entity_id,
                name=label.name if (label := labels.get((f.entity_type, f.entity_id))) else None,
                source=f.source,
                created_at=f.created_at,
                live_at=f.live_at,
            )
            for f in follows
        ],
        imports=[
            ExportImport(
                source=job.source,
                status=job.status,
                error=job.error,
                tmdb_username=job.tmdb_username,
                rows_total=job.rows_total,
                rows_done=job.rows_done,
                follows_created=job.follows_created,
                unmatched=job.unmatched,
                created_at=job.created_at,
                started_at=job.started_at,
                finished_at=job.finished_at,
                candidates=candidates[job.id],
            )
            for job in jobs
        ],
        notifications=[
            ExportNotification(
                event_id=n.event_id,
                kind=n.kind,
                channel=n.channel,
                status=n.status,
                created_at=n.created_at,
                sent_at=n.sent_at,
            )
            for n in notifications
        ],
        sessions=[
            ExportSession(
                id=s.public_id,
                user_agent=s.user_agent,
                ip=_ip(s.ip),
                created_at=s.created_at,
                last_seen_at=s.last_seen_at,
                expires_at=s.expires_at,
            )
            for s in sessions
        ],
        sign_in_attempts=[
            ExportSignInAttempt(attempted_at=a.attempted_at, ip=_ip(a.ip)) for a in attempts
        ],
        email_requests=[
            ExportEmailRequest(
                purpose=t.purpose,
                new_email=t.new_email,
                created_at=t.created_at,
                expires_at=t.expires_at,
                consumed_at=t.consumed_at,
            )
            for t in email_tokens
        ],
        invites=[ExportInvite(code=i.code, consumed_at=i.consumed_at) for i in invites],
        waitlist=(
            None if waitlist_entry is None else ExportWaitlist(joined_at=waitlist_entry.created_at)
        ),
        subscription=(
            None
            if subscription is None
            else ExportSubscription(
                plan=subscription.plan,
                status=subscription.status,
                started_at=subscription.started_at,
                trial_end=subscription.trial_end,
                current_period_end=subscription.current_period_end,
                cancel_at_period_end=subscription.cancel_at_period_end,
                paid_until=subscription.paid_until,
                unit_amount=subscription.unit_amount,
                stripe_customer_id=subscription.stripe_customer_id,
                other_stripe_customer_ids=subscription.other_stripe_customer_ids,
                stripe_subscription_id=subscription.stripe_subscription_id,
            )
        ),
    )
