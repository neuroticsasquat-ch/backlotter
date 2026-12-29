import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import cast

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.deletion import is_pending_deletion
from upmovies.app.errors import (
    AccountPendingDeletion,
    EmailInUse,
    InvalidCredentials,
    InvalidInvite,
)
from upmovies.app.models import Invite, User
from upmovies.app.onboarding import is_onboarded
from upmovies.app.passwords import hash_password, verify_password
from upmovies.app.repos import login_attempt_repo, session_repo, user_repo
from upmovies.app.services import email_change_service, invite_service, waitlist_service
from upmovies.app.tokens import new_csrf_token, new_session_id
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


async def signup(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str,
    invite_code: str | None,
    require_invite: bool,
    ttl_days: int,
    user_agent: str | None,
    ip: str | None,
) -> tuple[User, str, str]:
    """Create a new user, open a session, and return (user, session_id, csrf_token).

    Since NEU-1343 an invite is optional (D-18): a code that is supplied is validated up
    front and consumed in the same transaction as the user, and one that is absent is simply
    not a factor — unless `require_invite`, which is `SIGNUP_OPEN` turned off and restores
    the old requirement. Raises InvalidInvite for a code that does not grant this signup, and
    for a missing one while the requirement stands. Raises EmailInUse on duplicate email.

    The bot check is deliberately *not* here: it is an outbound HTTP call about the request,
    not about the account, and it has already happened by the time this is reached
    (`routers/auth.py`)."""
    invite: Invite | None = None
    if invite_code is not None:
        invite = await invite_service.redeem(db, code=invite_code, email=email)
    elif require_invite:
        raise InvalidInvite()

    password_hash = hash_password(password)
    try:
        user = await user_repo.create(
            db, email=email, password_hash=password_hash, display_name=display_name
        )
    except IntegrityError as err:
        await db.rollback()
        raise EmailInUse() from err

    if invite is not None:
        await invite_service.consume(db, invite=invite, user_id=user.id, now=datetime.now(UTC))
    # A bare waitlist entry for this address becomes the account's (WL-10), in this commit.
    await waitlist_service.adopt_on_signup(db, user_id=user.id, email=user.email)

    sess_id, csrf = await open_session(
        db, user=user, ttl_days=ttl_days, user_agent=user_agent, ip=ip
    )
    await db.commit()
    await db.refresh(user)
    return user, sess_id, csrf


async def create_for_buyer(db: AsyncSession, *, email: str, name: str | None) -> User:
    """Create the account of somebody who paid before having one (SB-6). `name` is what they
    gave Stripe, if anything. Caller commits.

    Its password is a random one nobody is ever told, and its address is unverified, until the
    mailed set-password link is spent (`reset_service.consume_set_password`). A bare waitlist
    entry for the address becomes the account's, as at signup (WL-10).

    `IntegrityError` when the address was taken since the caller looked it up."""
    user = await user_repo.create(
        db,
        email=email,
        password_hash=hash_password(secrets.token_urlsafe(32)),
        display_name=buyer_display_name(name, email=email),
    )
    await waitlist_service.adopt_on_signup(db, user_id=user.id, email=user.email)
    return user


def buyer_display_name(name: str | None, *, email: str) -> str:
    """The name given to Stripe, made to fit `dto.DisplayName`, or else the address's local
    part. A control character would otherwise reach the plain-text mails that greet by name."""
    cleaned = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", name or "").split())
    return (cleaned or email.partition("@")[0])[:100].strip()


async def _check_credentials(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    ip: str | None,
    lockout_threshold: int,
    lockout_window_minutes: int,
) -> User:
    """The lockout and password checks that sign-in and restore share (AM-16): one code path,
    so the two routes cannot drift into answering a guess differently.

    Returns the user once both pass, having cleared the address's failed attempts (not yet
    committed). Raises InvalidCredentials on a bad email or password OR when the email has hit
    the brute-force threshold — the same error for all three, so an attacker can't tell
    whether they're locked out. A failure is recorded and committed before it is raised."""
    since = datetime.now(UTC) - timedelta(minutes=lockout_window_minutes)
    failures = await login_attempt_repo.count_since(db, email=email, since=since)
    if failures >= lockout_threshold:
        raise InvalidCredentials()

    user = await user_repo.get_by_email(db, email)
    if user is None or not verify_password(password, user.password_hash):
        await login_attempt_repo.record(db, email=email, ip=ip)
        await db.commit()
        raise InvalidCredentials()

    # The right password — wipe the slate clean, pending deletion or not.
    await login_attempt_repo.clear_for_email(db, email=email)
    return user


async def open_session(
    db: AsyncSession, *, user: User, ttl_days: int, user_agent: str | None, ip: str | None
) -> tuple[str, str]:
    """Create a session row for the user (not yet committed). Returns (session_id, csrf)."""
    sess_id = new_session_id()
    csrf = new_csrf_token()
    await session_repo.create(
        db,
        session_id=sess_id,
        user_id=user.id,
        ttl_days=ttl_days,
        user_agent=user_agent,
        ip=ip,
    )
    return sess_id, csrf


async def authenticate(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    ttl_days: int,
    user_agent: str | None,
    ip: str | None,
    lockout_threshold: int = 5,
    lockout_window_minutes: int = 15,
) -> tuple[User, str, str]:
    """Verify credentials, open a new session, return (user, session_id, csrf_token).

    Raises InvalidCredentials as `_check_credentials` does. Raises AccountPendingDeletion,
    opening no session, when the credentials are right but the account is pending deletion
    (AM-15): signing in alone restores nothing, `restore` does. The cleared attempts are
    committed first, because the password was right."""
    user = await _check_credentials(
        db,
        email=email,
        password=password,
        ip=ip,
        lockout_threshold=lockout_threshold,
        lockout_window_minutes=lockout_window_minutes,
    )
    if is_pending_deletion(user):
        # Read before the commit, so the date never depends on the session's expiry setting.
        # `is_pending_deletion` has just said it is set; the cast only tells pyright.
        purge_after = cast(datetime, user.purge_after)
        await db.commit()
        raise AccountPendingDeletion(purge_after)

    sess_id, csrf = await open_session(
        db, user=user, ttl_days=ttl_days, user_agent=user_agent, ip=ip
    )
    await db.commit()
    return user, sess_id, csrf


async def restore(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    ttl_days: int,
    user_agent: str | None,
    ip: str | None,
    lockout_threshold: int = 5,
    lockout_window_minutes: int = 15,
) -> tuple[User, str, str]:
    """Take an account out of pending deletion and sign it in (AM-16). Returns what
    `authenticate` returns.

    Shares sign-in's lockout and password check, so a wrong guess here counts toward the same
    lockout and answers the same InvalidCredentials. On an account that is not pending it is
    simply a sign-in, so a double click is harmless. A purged account has no user row, so it
    is InvalidCredentials like any unknown address."""
    user = await _check_credentials(
        db,
        email=email,
        password=password,
        ip=ip,
        lockout_threshold=lockout_threshold,
        lockout_window_minutes=lockout_window_minutes,
    )
    await user_repo.set_purge_after(db, user, None)
    sess_id, csrf = await open_session(
        db, user=user, ttl_days=ttl_days, user_agent=user_agent, ip=ip
    )
    await db.commit()
    await db.refresh(user)
    return user, sess_id, csrf


async def logout(db: AsyncSession, *, session_id: str) -> None:
    """Delete the session row. No-op if session doesn't exist."""
    await session_repo.delete(db, session_id)
    await db.commit()


async def change_password(
    db: AsyncSession,
    *,
    user: User,
    current_password: str,
    new_password: str,
    ttl_days: int,
    user_agent: str | None,
    ip: str | None,
) -> tuple[str, str]:
    """Verify current password, rotate to new password, invalidate all existing
    sessions, create a new one. Returns (session_id, csrf_token).
    Raises InvalidCredentials if current_password is wrong."""
    if not verify_password(current_password, user.password_hash):
        raise InvalidCredentials()

    await user_repo.update_password_hash(db, user, hash_password(new_password))
    await session_repo.delete_all_for_user(db, user.id)
    # And revoke any pending address change (NEU-1341). The notice mailed to the old address
    # tells its owner that changing the password is how they stop a move they did not ask for,
    # and a token already sitting in the requester's inbox would otherwise outlive the password
    # it was authorised with.
    await email_change_service.retire_pending(db, user_id=user.id, now=datetime.now(UTC))

    sess_id = new_session_id()
    csrf = new_csrf_token()
    await session_repo.create(
        db,
        session_id=sess_id,
        user_id=user.id,
        ttl_days=ttl_days,
        user_agent=user_agent,
        ip=ip,
    )
    await db.commit()
    return sess_id, csrf


async def change_display_name(
    db: AsyncSession, *, user: User, display_name: str, current_password: str
) -> User:
    """Verify the password, then set the account's display name (AM-4). Returns the user.

    Sessions are left alone: a name is not a credential, so there is nothing for a session
    opened under the old one to have been granted. Sending the current name is not an error,
    just a write that changes nothing. Raises InvalidCredentials if the password is wrong."""
    if not verify_password(current_password, user.password_hash):
        raise InvalidCredentials()

    await user_repo.update_display_name(db, user, display_name)
    await db.commit()
    await db.refresh(user)
    return user


async def complete_onboarding(db: AsyncSession, *, user: User) -> User:
    """Mark the account as having reached the last onboarding step (IO-8). Returns the user.

    Only the first call writes: an account already marked keeps the date it was first marked
    on, so a second visit to the last step, or a retried request, changes nothing.

    Does not check entitlement: the route's `require_entitled()` gate does (IO-8)."""
    if not is_onboarded(user):
        await user_repo.mark_onboarded(db, user.id, datetime.now(UTC))
        await db.commit()
        await db.refresh(user)
    return user


def purge_date_label(purge_after: datetime) -> str:
    """The purge date as the notice states it: the day only, in UTC, spelled by
    `mail.dates.day_heading` ("Monday, December 14, 2026") as the digest spells it. No time of
    day, because the purge runs on a daily slot, not at the instant stored."""
    return day_heading(purge_after.astimezone(UTC).date())


def login_url(settings: Settings) -> str:
    """The frontend's `/login`, where a pending account's owner signs in and chooses Restore.
    `public_base_url` for the reason the reset link uses it: the API origin would open as a
    JSON error page in the reader's mail client."""
    return f"{settings.public_base_url.rstrip('/')}/login"


async def send_deletion_notice(
    mailer: Mailer, *, user: User, purge_after: datetime, settings: Settings
) -> MessageId | None:
    """Tell the account's address that deletion was requested (AM-19). Returns the provider's
    id, or None if the send failed.

    A failure is logged, not raised, as `reset_service.send` does: the account is already
    pending by the time this runs, and failing the request would tell the caller it had not
    been, when it has. Sent whether or not the address is verified, as the reset mail is: the
    point of the mail is to reach whoever holds the inbox, so that a deletion they did not
    ask for can be undone within the grace period."""
    try:
        return await mailer.send(
            to=user.email,
            template=ACCOUNT_DELETION,
            context={
                "display_name": user.display_name,
                "product_name": settings.product_name,
                "purge_date": purge_date_label(purge_after),
                "login_url": login_url(settings),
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
    mailer: Mailer,
    settings: Settings,
) -> datetime:
    """Verify the password, then put the account pending deletion (AM-14, ADR-0030), and mail
    the account's address that it is (AM-19). Returns the instant after which it may be
    purged.

    Nothing the account owns is removed: the purge task does that, later. Every session is
    dropped, so the owner is signed out everywhere at once, and a pending email change is
    retired, so a link already in some inbox cannot move the address of an account its owner
    is leaving. Reset and verification tokens are left alone on purpose: a reader who has
    forgotten the password can still reset it, sign in and restore.

    The mail goes after the commit, so it never announces a deletion that was rolled back,
    and a failed send does not fail the request (`send_deletion_notice`).

    Raises InvalidCredentials if the password is wrong, having changed and sent nothing."""
    if not verify_password(password, user.password_hash):
        raise InvalidCredentials()

    now = datetime.now(UTC)
    purge_after = now + timedelta(days=settings.account_deletion_grace_days)
    await user_repo.set_purge_after(db, user, purge_after)
    await session_repo.delete_all_for_user(db, user.id)
    await email_change_service.retire_pending(db, user_id=user.id, now=now)
    await db.commit()
    await send_deletion_notice(mailer, user=user, purge_after=purge_after, settings=settings)
    return purge_after


async def resolve_session_user(db: AsyncSession, *, session_id: str | None) -> User | None:
    """Given a cookie value, return the User if the session is valid.
    Touches the session and commits. Returns None if invalid."""
    if not session_id:
        return None

    sess = await session_repo.get_active(db, session_id)
    if sess is None:
        return None

    user = await user_repo.get_by_id(db, sess.user_id)
    if user is None:  # pragma: no cover  -- defensive: FK cascade prevents this
        return None
    # A belt to `request_deletion`'s braces (AM-15): that request drops every session, but a
    # session opened in a race with it would otherwise outlive the request.
    if is_pending_deletion(user):
        return None

    await session_repo.touch(db, session_id)
    await db.commit()
    return user
