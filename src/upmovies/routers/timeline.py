"""`GET /me/timeline`: the grouped feed over what the user's live follows deliver (EF-3, D-12),
open to every signed-in account (FT-2).

A timeline row is a feed row with a reach (FB-13, ADR-0022): one per (reach, film, day,
section), `via` null for a title follow and naming the person, studio or franchise otherwise. A
film-day reached both ways is two rows. The DTO is `/feed/grouped`'s — whose rows all carry
`via: null` — and day pagination means what it means there, which is what lets the client
render either on `/` once `me` resolves.

A free account reads it as an entitled one does, over its live follows alone
(`follow_queries.live_follows`), so the only refusal is the 401 of a caller with no session.
Authentication is applied once at the router, as in `routers/follows.py`. Read-only, so no
CSRF."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.models import User
from upmovies.config import Settings, get_settings
from upmovies.deps import get_current_user, get_session
from upmovies.public import service
from upmovies.public.dto import FeedDayResponse

router = APIRouter(prefix="/me/timeline", tags=["me"], dependencies=[Depends(get_current_user)])


@router.get("", response_model=FeedDayResponse)
async def get_timeline(
    # limit/offset count distinct days, as on `/feed/grouped` — same bounds, so a client
    # switching between the two keeps its page size.
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FeedDayResponse:
    return await service.get_timeline(
        session,
        user_id=user.id,
        free_follow_limit=settings.free_follow_limit,
        limit=limit,
        offset=offset,
    )
