"""Whether an account is pending deletion — the one place that reads `User.purge_after` in a
condition (AM-13, ADR-0030).

The third of the "is this account X?" modules, beside `app/verification.py` and
`app/entitlements.py`, and shaped like them: a predicate for a request that holds a loaded
user, and SQL clauses for the passes that select many — the gates' clause, and the purge
task's (AM-22), which selects the accounts whose date has passed. Every gate that refuses a
pending account — sign-in, the session belt, the notify pass, the digest sender and the iCal
feed (AM-18) — imports one of the first two rather than re-deriving `purge_after is not None`.

An account stays pending until it is restored or purged, including after its date has passed
and before the purge task has reached it: the date says when it *may* be purged, not that it
has stopped being an account somebody can restore."""

from datetime import datetime

from sqlalchemy import ColumnElement

from upmovies.app.models import User


def is_pending_deletion(user: User) -> bool:
    """True while this account's owner has asked for it to be deleted and it has been neither
    restored nor purged."""
    return user.purge_after is not None


def not_pending_deletion_clause() -> ColumnElement[bool]:
    """The batch form of the same rule, negated: a predicate over `app.user` that keeps the
    accounts that are *not* pending deletion, for a pass selecting recipients."""
    return User.purge_after.is_(None)


def due_for_purge_clause(now: datetime) -> ColumnElement[bool]:
    """A predicate over `app.user` that keeps the accounts the purge task may remove at `now`:
    pending deletion, with a date that has passed. A NULL `purge_after` fails the comparison,
    so an account that is not pending never matches."""
    return User.purge_after <= now
