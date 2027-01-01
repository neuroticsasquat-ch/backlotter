from __future__ import annotations

from datetime import datetime


class DomainError(Exception):
    """Base for app-level expected errors."""


class EmailInUse(DomainError):
    pass


class InvalidCredentials(DomainError):
    pass


class AccountPendingDeletion(DomainError):
    """The right password for an account whose owner has asked for it to be deleted (AM-15).

    Raised only once the lockout and password checks have both passed, so the state is visible
    only to someone who already holds the password. Carries the date it may be purged after,
    which the caller shows so the owner can decide whether to restore it."""

    def __init__(self, purge_after: datetime) -> None:
        super().__init__(purge_after)
        self.purge_after = purge_after


class NotFound(DomainError):
    pass


class FollowLimitReached(DomainError):
    """A free account at the follow limit asked for another follow (FT-3)."""


class EntitlementRequired(DomainError):
    """A free account asked for something only an entitled one has, where the refusal depends
    on what was asked and so cannot be a route's `require_entitled()`."""


class AlreadySubscribed(DomainError):
    """The account has a subscription that has not ended, and can have only one."""


class CurrentSession(DomainError):
    """The caller asked to end the session they are using (AM-7). That is signing out, which
    has its own route."""


class InvalidInvite(DomainError):
    """Invite code is unknown, already consumed, or doesn't match the signup email."""


class InvalidToken(DomainError):
    """A mailed token is unknown, already consumed, expired, or issued for another purpose.

    One error for all four, because the holder of a link is told the same thing either way —
    ask for a new one — and distinguishing them would say whether a token ever existed."""
