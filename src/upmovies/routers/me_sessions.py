"""`/me/sessions`: list the account's live sessions, end one, end all the others (AM-5 to AM-7,
NEU-2595).

Open to every signed-in account, entitled or not (AM-3), so the gate is `get_current_user`,
applied once at the router. Both deletes carry `require_csrf`; neither asks for a password —
ending a session takes access away, it grants none. A session is named only by its
`public_id`: its primary key is the cookie value, which no response carries.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import SessionListResponse, SessionOut
from upmovies.app.errors import CurrentSession, NotFound
from upmovies.app.models import User
from upmovies.app.services import session_service
from upmovies.config import Settings, get_settings
from upmovies.deps import get_current_user, get_session, require_csrf

router = APIRouter(prefix="/me/sessions", tags=["me"], dependencies=[Depends(get_current_user)])


def _current_session_id(request: Request, settings: Settings) -> str:
    """The caller's session cookie. `get_current_user` has already resolved it to a live
    session, so it is present here."""
    return request.cookies.get(settings.session_cookie_name, "")


@router.get("", response_model=SessionListResponse)
async def list_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> SessionListResponse:
    rows = await session_service.list_live(
        db, user_id=user.id, current_session_id=_current_session_id(request, settings)
    )
    return SessionListResponse(
        items=[
            SessionOut(
                id=sess.public_id,
                user_agent=sess.user_agent,
                # asyncpg hands INET back as an `ipaddress` object.
                ip=str(sess.ip) if sess.ip is not None else None,
                created_at=sess.created_at,
                last_seen_at=sess.last_seen_at,
                current=current,
            )
            for sess, current in rows
        ]
    )


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def end_other_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    await session_service.end_others(
        db, user_id=user.id, current_session_id=_current_session_id(request, settings)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{public_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def end_session(
    public_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    # Typed `str`, not `UUID`: a handle that is not a UUID names no session either, and AM-7
    # answers every such id with the one 404 rather than FastAPI's 422.
    try:
        handle = UUID(public_id)
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="session_not_found"
        ) from err
    try:
        await session_service.end_one(
            db,
            user_id=user.id,
            current_session_id=_current_session_id(request, settings),
            public_id=handle,
        )
    except NotFound as err:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="session_not_found"
        ) from err
    except CurrentSession as err:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="current_session") from err
    return Response(status_code=status.HTTP_204_NO_CONTENT)
