"""`/waitlist`: a visitor asks to be told when subscriptions open (WL-9).

Public: no session and no CSRF, because the caller has no account. An account joins as itself
through `/me/waitlist` (M3), not here. The address is the whole of what is kept (WL-4), and
joining sends no mail (WL-5), so this route cannot be used to mail an address its holder did
not type."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import WaitlistJoinRequest
from upmovies.app.rate_limit import rate_limit
from upmovies.app.services import waitlist_service
from upmovies.app.turnstile import Verifier
from upmovies.config import Settings, get_settings
from upmovies.deps import get_session, get_turnstile, require_solved_challenge

router = APIRouter(prefix="/waitlist", tags=["waitlist"])


@router.post(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit("waitlist"))],
)
async def join(
    payload: WaitlistJoinRequest,
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    verifier: Verifier = Depends(get_turnstile),
) -> Response:
    """Put an address on the waitlist.

    The checks run in WL-9's order. A closed waitlist refuses first, before the challenge is
    verified, so a refusal does not spend the visitor's single-use token. Then Turnstile, with
    signup's two answers. After that the answer is `204` whatever the address was: new,
    already on the list, or an account's (WL-8). A different answer would tell a stranger
    which addresses are on the list or have accounts."""
    if not settings.waitlist_open:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="waitlist_closed")
    await require_solved_challenge(verifier, payload.turnstile_token)
    await waitlist_service.join_as_visitor(db, email=str(payload.email))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
