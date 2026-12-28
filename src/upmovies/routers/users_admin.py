"""Session + is_admin + CSRF protected endpoints for listing accounts and giving or ending their
comps from the admin UI (D-38).

Human-facing, so `require_current_admin` (session cookie + `is_admin`) rather than the
machine-facing `ADMIN_TOKEN` `require_admin` — the same gate `/admin/invites` next door sits behind
since NEU-1408, whose shape this otherwise borrows. Granting access is a decision a person makes
about another person, and the audit line it writes is only worth writing if it names one.

These routes write `app.user.comp_until`, the admin's side of access (SB-10), and nothing of a
subscription. `entitled_until`, which every gate reads, is derived from the two sides."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import AdminUserOut, AdminUserPage, EntitlementGrantRequest
from upmovies.app.errors import NotFound
from upmovies.app.models import User
from upmovies.app.services import entitlement_service
from upmovies.app.services.entitlement_service import Account
from upmovies.deps import get_session, require_csrf, require_current_admin

router = APIRouter(
    prefix="/admin/users",
    tags=["admin"],
    dependencies=[Depends(require_current_admin)],
)


def _to_out(account: Account) -> AdminUserOut:
    user = account.user
    subscription = account.subscription
    return AdminUserOut(
        id=user.id,
        email=user.email,
        is_admin=user.is_admin,
        email_verified_at=user.email_verified_at,
        entitled_until=user.entitled_until,
        comp_until=user.comp_until,
        subscription_status=subscription.status if subscription else None,
        subscription_plan=subscription.plan if subscription else None,
        created_at=user.created_at,
        purge_after=user.purge_after,
    )


@router.get("", response_model=AdminUserPage)
async def list_users(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    q: str | None = Query(default=None, max_length=320),
    db: AsyncSession = Depends(get_session),
) -> AdminUserPage:
    """Accounts, newest first, optionally narrowed to those whose address contains `q`.

    An expired comp keeps its date rather than reading as never given: the page renders the raw
    `comp_until`, so "lapsed last month" and "never had one" are distinguishable, which is the
    difference between extending a comp and giving one."""
    items, total = await entitlement_service.list_accounts(
        db, limit=limit, offset=offset, email_query=q
    )
    return AdminUserPage(items=[_to_out(a) for a in items], total=total, limit=limit, offset=offset)


@router.put(
    "/{user_id}/entitlement",
    response_model=AdminUserOut,
    dependencies=[Depends(require_csrf)],
)
async def grant_entitlement(
    user_id: UUID,
    payload: EntitlementGrantRequest,
    db: AsyncSession = Depends(get_session),
    admin: User = Depends(require_current_admin),
) -> AdminUserOut:
    """Set the date this account's comp runs to — the one write that gives or extends a comp.
    A longer subscription still decides `entitled_until`, which the reply carries beside it.

    PUT rather than POST because it is idempotent by construction: the body carries the new
    expiry outright rather than a duration to add, so replaying it lands the same date. An
    admin extending a grant is choosing a date on a picker, not asking for "another year"."""
    try:
        account = await entitlement_service.grant(
            db, user_id=user_id, comp_until=payload.comp_until, granted_by=admin
        )
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found"
        ) from None
    return _to_out(account)


@router.delete(
    "/{user_id}/entitlement",
    response_model=AdminUserOut,
    dependencies=[Depends(require_csrf)],
)
async def revoke_entitlement(
    user_id: UUID,
    db: AsyncSession = Depends(get_session),
    admin: User = Depends(require_current_admin),
) -> AdminUserOut:
    """End this account's comp. Access ends with it unless a subscription still runs.

    Returns the account rather than 204 so the users page can re-render the row it just changed
    without a second round trip, matching the grant above."""
    try:
        account = await entitlement_service.revoke(db, user_id=user_id, revoked_by=admin)
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="user_not_found"
        ) from None
    return _to_out(account)
