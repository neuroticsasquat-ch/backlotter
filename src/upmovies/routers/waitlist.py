"""`/waitlist`: a visitor asks to be told when subscriptions open (WL-9), and the remove link
takes an entry off again (WL-13).

Public: no session and no CSRF, because the caller has no account. An account joins as itself
through `/me/waitlist` (M3), not here. The address is the whole of what is kept (WL-4), and
joining sends no mail (WL-5), so this route cannot be used to mail an address its holder did
not type.

The remove link is modelled on `/digest/unsubscribe/{token}` (`routers/digest.py`): the token
is the whole credential, both methods write, the POST is the RFC 8058 one-click target the
launch notice's `List-Unsubscribe-Post` will name, and the GET redirects to the site. It
differs in one answer. The digest route 404s a token that names nobody, because it flips a
setting on a row that survives, so an unknown token there is a broken link. This one deletes
the row, so a second click on a working link *is* an unknown token, and it must still land on
"you're off the waitlist". Both methods therefore answer the same whether the token matched or
not. Link scanners that prefetch the GET will remove an entry; that is accepted, since the link
only ever appears in the launch notice, the one mail the entry was owed (WL-15). The waitlist
switch does not reach it either: `WAITLIST_OPEN=false` stops joins, never removals (WL-16)."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import WaitlistJoinRequest
from upmovies.app.rate_limit import rate_limit
from upmovies.app.services import waitlist_service
from upmovies.app.turnstile import Verifier
from upmovies.config import Settings, get_settings
from upmovies.deps import get_session, get_turnstile, require_solved_challenge

router = APIRouter(prefix="/waitlist", tags=["waitlist"])

_remove_limit = Depends(rate_limit("waitlist_remove"))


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


@router.post(
    "/remove/{token}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[_remove_limit],
)
async def remove(token: str, db: AsyncSession = Depends(get_session)) -> Response:
    """The one-click POST a mailbox provider makes (RFC 8058). Deletes the entry, bare or held;
    `204` whether or not the token named one. The `List-Unsubscribe=One-Click` form body it
    carries is not read: the URL says everything."""
    await waitlist_service.remove_by_token(db, token=token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/remove/{token}",
    status_code=status.HTTP_302_FOUND,
    response_class=RedirectResponse,
    dependencies=[_remove_limit],
)
async def remove_via_link(
    token: str,
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """The same removal for a client that opens the link, then a redirect to `/waitlist`,
    which confirms it (`?removed=1`) above the form that puts the reader back on."""
    await waitlist_service.remove_by_token(db, token=token)
    return RedirectResponse(
        url=f"{settings.public_base_url.rstrip('/')}/waitlist?removed=1",
        status_code=status.HTTP_302_FOUND,
    )
