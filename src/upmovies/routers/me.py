from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import AccountDeleteRequest, AuthedUserOut, DisplayNameChangeRequest
from upmovies.app.entitlements import is_entitled
from upmovies.app.errors import InvalidCredentials
from upmovies.app.models import User
from upmovies.app.services import account_service
from upmovies.app.verification import is_verified
from upmovies.config import Settings, get_settings
from upmovies.deps import get_current_user, get_session, require_csrf

router = APIRouter(tags=["me"])


def _authed_user_out(request: Request, user: User, settings: Settings) -> AuthedUserOut:
    """The account as `GET /me` answers it, carrying the CSRF token the caller already holds."""
    return AuthedUserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        email_verified=is_verified(user),
        entitled=is_entitled(user),
        created_at=user.created_at,
        csrf_token=request.cookies.get(settings.csrf_cookie_name, ""),
    )


@router.get("/me", response_model=AuthedUserOut)
async def me(
    request: Request,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> AuthedUserOut:
    return _authed_user_out(request, user, settings)


@router.patch(
    "/me",
    response_model=AuthedUserOut,
    dependencies=[Depends(require_csrf)],
)
async def update_me(
    payload: DisplayNameChangeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthedUserOut:
    """Change the display name, password-confirmed (AM-4). Open to every signed-in account,
    entitled or not (AM-3), and the session is not rotated: the answer carries the CSRF token
    the caller already holds, so the frontend can write it straight into its `["me"]` query."""
    try:
        user = await account_service.change_display_name(
            db,
            user=user,
            display_name=payload.display_name,
            current_password=payload.current_password,
        )
    except InvalidCredentials as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials"
        ) from err
    return _authed_user_out(request, user, settings)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def delete_me(
    payload: AccountDeleteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    try:
        await account_service.delete_account(db, user=user, password=payload.password)
    except InvalidCredentials as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials"
        ) from err
    return Response(status_code=status.HTTP_204_NO_CONTENT)
