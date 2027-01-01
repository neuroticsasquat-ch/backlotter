"""Whether a user's email address is confirmed — the one place that reads
`User.email_verified_at`.

A module of its own, beside the entitlement seam (`app/entitlements.py`), so that every caller
imports a named rule and none re-derives `email_verified_at is not None`.

Verification gates three things. Outbound mail: the notify and digest passes mail a verified
address only (D-31). And, since ADR-0039, following (FT-4): `POST /me/follows` and the routes
that start or confirm an import carry `require_verified()`, for every account, entitled or
not, because each follow adds its person or film to what the sweep and the provider poll fetch
from TMDB. A route that changes which follows are live takes it too. And opening a Checkout
(FT-13), so that nobody pays for an account they cannot sign in to. Reading is not gated by
it: an unverified account keeps its feed, its calendar and its settings.

Three entry points, shaped like the entitlement module's:

- `is_verified(user)` — the rule itself, over a loaded row.
- `require_verified()` — the request-time checkpoint, a FastAPI dependency.
- `verified_user_clause()` — the batch form. It selects *recipients*, and the pass records the
  users it excludes as `suppressed` instead of skipping them."""

from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, status
from sqlalchemy import ColumnElement

from upmovies.app.models import User
from upmovies.deps import get_current_user


def is_verified(user: User) -> bool:
    """True once this user has confirmed their email address."""
    return user.email_verified_at is not None


def require_verified() -> Callable[[User], Awaitable[User]]:
    """The request-time gate: `Depends(require_verified())` on a route that makes a follow or
    changes which are live (FT-4), or opens a Checkout (FT-13).

    A factory returning the dependency, as `require_entitled()` is, so the two read alike at a
    call site that carries both. `403 verification_required`, and 403 for the reason that gate
    gives: the caller is signed in (`get_current_user` already answered 401 if not), so the
    reason is theirs to have, and it is what the site's "Confirm your email to follow" prompt
    is opened by (FT-20)."""

    async def dependency(user: User = Depends(get_current_user)) -> User:
        if not is_verified(user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="verification_required"
            )
        return user

    return dependency


def verified_user_clause() -> ColumnElement[bool]:
    """The batch form of the same rule: a predicate over `app.user` for a pass that selects
    recipients rather than answering a request.

    Beside `deletion.not_pending_deletion_clause()` and shaped like it deliberately — D-31's
    suppression and AM-18's are one decision, made in the notify pass and read again by the
    digest before it sends, and a rule spelled in Python here and in SQL there would be two
    definitions of "may we mail this person"."""
    return User.email_verified_at.is_not(None)
