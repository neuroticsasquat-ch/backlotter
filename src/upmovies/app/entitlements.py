"""Whether an account is entitled — the one place that reads `User.entitled_until`.

An account is **entitled** while it has what only a subscription or a comp gives: follows
without the follow limit, the daily digest, imports and the iCal feed (`CONTEXT.md`, ADR-0039).
An account that is not entitled is a **free account**, never a locked one: once its address is
verified it follows up to the limit and reads My feed, its own calendar and its settings, so
none of those routes carries this gate. What the gate stays on is each **locked** feature.
Every caller imports a named rule from here and none re-derives `entitled_until > now()`.

Three entry points because the gate has two kinds of checkpoint and one of them cannot use a
dependency (D-39):

- `is_entitled(user)` — the rule itself, over a loaded row. Also what decides the parts of an
  open route that differ for a free account: the follow limit (`follow_service.follow`), the
  daily cadence (`settings_service.update`) and the iCal token (`routers/user_settings.py`).
- `require_entitled()` — the request-time checkpoint, a FastAPI dependency for a route that is
  wholly a locked feature: both import routers, the iCal token rotation and
  `POST /me/onboarding/complete`.
- `entitled_user_clause()` — the batch-time checkpoint, a SQL predicate for a statement that
  gets no protection from a route dependency: the token-addressed `.ics` feed,
  `follow_queries.live_follows`, where it is what gives an entitled account no limit, and
  `effective_cadence_clause()` below, where it is what gives one the daily digest. It does not
  decide who is mailed: a free account is (FT-10).

Note what is deliberately absent: any way to open access globally. There is no settings flag:
an account is entitled by its own row, which `entitlement_service.recompute` alone writes, from
the account's comp and its subscription."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, status
from sqlalchemy import ColumnElement, and_, case, func, not_

from upmovies.app.models import User
from upmovies.deps import get_current_user


def is_entitled(user: User) -> bool:
    """True while this account is entitled. False is a free account (FT-1).

    NULL — the default for every signup — is not entitled. A past `entitled_until` is not
    entitled either: that is how access ends, since rows are never deleted (D-38)."""
    return user.entitled_until is not None and user.entitled_until > datetime.now(UTC)


def require_entitled() -> Callable[[User], Awaitable[User]]:
    """The request-time gate: `Depends(require_entitled())` on a route that is wholly a locked
    feature, one a free account cannot use at all.

    A factory returning the dependency, rather than a bare dependency function, so the call
    site reads as the gate being *applied* here — matching `rate_limit("bucket")` next door —
    and so a future grant scope can be passed without touching every route.

    403 rather than 404: the caller is authenticated (`get_current_user` already answered 401
    if not), so hiding the route's existence from them buys nothing and costs them the reason.
    The one surface that does hide is `/calendar/{token}.ics`, whose token is unauthenticated
    and must not confirm that it is valid — that route answers 404 and therefore does not use
    this dependency (D-39)."""

    async def dependency(user: User = Depends(get_current_user)) -> User:
        if not is_entitled(user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="entitlement_required"
            )
        return user

    return dependency


def entitled_user_clause() -> ColumnElement[bool]:
    """The batch-time gate: a predicate over `app.user` for a query that selects recipients.

    `func.now()` rather than a Python timestamp so the rule is spelled once, in SQL, exactly as
    D-37 states it — a pass that filtered on a timestamp it computed itself would be a second
    copy of the rule, free to drift from `is_entitled`.

    Note what it does *not* buy, since the name invites the assumption: Postgres `now()` is
    `transaction_timestamp()`, fixed when the transaction began, not a fresh reading per row.
    Every row a long pass examines inside one transaction is therefore judged against the same
    instant. That is the behaviour to want here — a digest run should not post to half its
    recipients under one clock and half under another — but a pass that needs the wall clock as
    it advances must commit between batches rather than reach for `clock_timestamp()`."""
    return and_(User.entitled_until.is_not(None), User.entitled_until > func.now())


def effective_cadence_clause(cadence: ColumnElement[str]) -> ColumnElement[str]:
    """The digest cadence an account gets when `cadence` is the one it stored or is being shown:
    `weekly` for `daily` on a free account, else `cadence` as it is (FT-11). For a query that
    selects from `app.user`.

    Worked out on every read and stored nowhere, so a `daily` chosen while entitled is daily
    again the moment the account is. The digest's recipient query and `render_digest` both read
    it, so the admin preview cannot disagree with the send. `settings_service.update` refuses to
    store `daily` for a free account by the same rule, over the row it holds (`is_entitled`)."""
    return case((and_(cadence == "daily", not_(entitled_user_clause())), "weekly"), else_=cadence)
