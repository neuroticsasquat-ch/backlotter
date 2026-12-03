"""`/me/waitlist`: a signed-in account joins the waitlist as itself, sees when it joined, and
leaves (WL-12, NEU-2632).

Open to every signed-in account, so the gate is `get_current_user`, applied at the
router, and never entitlement: which accounts are *offered* the control is the frontend's
question (WL-19). Verification is not asked either (WL-6). The two writes carry `require_csrf`.

A visitor without an account joins through `POST /waitlist` instead (`routers/waitlist.py`).
The answer here is never a remove token: the session is this route's credential, and the
token is the launch notice's.

The waitlist switch closes joins only. `WAITLIST_OPEN=false` refuses `PUT` with
`403 waitlist_closed`; `DELETE` still answers `204`, because leaving is never refused (WL-16).
"""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import WaitlistMembershipOut
from upmovies.app.models import User
from upmovies.app.services import waitlist_service
from upmovies.config import Settings, get_settings
from upmovies.deps import get_current_user, get_session, require_csrf

router = APIRouter(prefix="/me/waitlist", tags=["me"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=WaitlistMembershipOut)
async def get_membership(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> WaitlistMembershipOut:
    return WaitlistMembershipOut(joined_at=await waitlist_service.joined_at(db, user_id=user.id))


@router.put("", response_model=WaitlistMembershipOut, dependencies=[Depends(require_csrf)])
async def join(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> WaitlistMembershipOut:
    """Join, or stay joined: a second call answers the date of the first."""
    if not settings.waitlist_open:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="waitlist_closed")
    joined = await waitlist_service.join_as_account(db, user_id=user.id)
    return WaitlistMembershipOut(joined_at=joined)


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def leave(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """Leave, whether or not the account was on the list, and whether or not it is open."""
    await waitlist_service.leave_as_account(db, user_id=user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
