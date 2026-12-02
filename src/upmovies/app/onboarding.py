"""Whether an account has finished onboarding — the one place that reads `User.onboarded_at`
in a condition. The data export copies the raw date; it decides nothing from it.

Beside `app/verification.py`, `app/entitlements.py` and `app/deletion.py`, and for their
reason: the frontend decides where a sign-in lands from this (IO-10), and every authed reply
carries it, so the rule is named once rather than re-derived as `onboarded_at is not None`
wherever an `AuthedUserOut` is built.

Note what this is not: an access gate. An account that has not finished onboarding reaches
everything its grant allows; the flag only decides whether sign-in offers `/welcome`."""

from sqlalchemy import ColumnElement

from upmovies.app.models import User


def is_onboarded(user: User) -> bool:
    """True once this account has reached the last onboarding step (IO-6, IO-7)."""
    return user.onboarded_at is not None


def not_onboarded_clause() -> ColumnElement[bool]:
    """The SQL form of the same rule, negated: a predicate over `app.user` for the write that
    marks an account, so the "only when it is NULL" of IO-8 holds in the database."""
    return User.onboarded_at.is_(None)
