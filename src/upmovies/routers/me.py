from datetime import UTC

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import (
    AccountDeleteRequest,
    AuthedUserOut,
    DeletionRequestedOut,
    DisplayNameChangeRequest,
    ExportRequest,
)
from upmovies.app.entitlements import is_entitled, require_entitled
from upmovies.app.errors import InvalidCredentials
from upmovies.app.models import User
from upmovies.app.onboarding import is_onboarded
from upmovies.app.rate_limit import rate_limit
from upmovies.app.services import account_service, export_service
from upmovies.app.verification import is_verified
from upmovies.auth_cookies import clear_auth_cookies
from upmovies.config import Settings, get_settings
from upmovies.deps import get_current_user, get_mailer, get_session, require_csrf
from upmovies.mail import Mailer

router = APIRouter(tags=["me"])

entitled = require_entitled()


def _authed_user_out(request: Request, user: User, settings: Settings) -> AuthedUserOut:
    """The account as `GET /me` answers it, carrying the CSRF token the caller already holds."""
    return AuthedUserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        email_verified=is_verified(user),
        entitled=is_entitled(user),
        onboarded=is_onboarded(user),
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


@router.post(
    "/me/onboarding/complete",
    response_model=AuthedUserOut,
    # The gate before the CSRF check, as the routers that apply it at router level have it:
    # a caller without a session is told 401, not that its CSRF header is missing.
    dependencies=[Depends(entitled), Depends(require_csrf)],
)
async def complete_onboarding(
    request: Request,
    user: User = Depends(entitled),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthedUserOut:
    """Mark the account as having reached the last onboarding step (IO-8). No body. Entitled
    accounts only, since onboarding is the subscriber's walk-through: an account without a
    grant that reaches the locked panel has not finished it, and is sent to `/welcome` at its
    first sign-in after a grant (IO-10).

    Idempotent: a second call leaves the first date in place and still answers 200. The answer
    carries the CSRF token the caller already holds, as `PATCH /me` does, so the frontend can
    write it straight into its `["me"]` query. No rate limit, as `PATCH /me` has none."""
    user = await account_service.complete_onboarding(db, user=user)
    return _authed_user_out(request, user, settings)


@router.delete(
    "/me",
    response_model=DeletionRequestedOut,
    dependencies=[Depends(require_csrf)],
)
async def delete_me(
    payload: AccountDeleteRequest,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    mailer: Mailer = Depends(get_mailer),
    settings: Settings = Depends(get_settings),
) -> DeletionRequestedOut:
    """Ask for this account to be deleted, password-confirmed (AM-14, ADR-0030). Deletes
    nothing: the account goes pending deletion until the returned date, every session is
    dropped, and the auth cookies are cleared as logout clears them. The owner restores it by
    signing in before then, and the account's address is told so (AM-19). No last-admin guard
    (AM-24): an admin has the same 14 days."""
    try:
        purge_after = await account_service.request_deletion(
            db,
            user=user,
            password=payload.password,
            mailer=mailer,
            settings=settings,
        )
    except InvalidCredentials as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials"
        ) from err
    clear_auth_cookies(response, settings)
    return DeletionRequestedOut(purge_after=purge_after)


@router.post(
    "/me/export",
    response_class=Response,
    responses={200: {"content": {"application/json": {}}, "model": export_service.AccountExport}},
    dependencies=[Depends(require_csrf), Depends(rate_limit("export"))],
)
async def export_me(
    payload: ExportRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    """The account's data export: everything the service records about it, password-confirmed
    (AM-10 to AM-12). Open to every signed-in account, entitled or not (AM-3). A POST although
    it changes nothing: the password belongs in a body, and a GET would put the file one
    link-click away from any page that can make the browser navigate.

    Answered as a JSON attachment the browser saves rather than renders, and `no-store`, so
    neither the browser nor anything between keeps a copy of the account's record."""
    try:
        document = await export_service.export_account(
            db, user=user, current_password=payload.current_password
        )
    except InvalidCredentials as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials"
        ) from err
    day = document.exported_at.astimezone(UTC).date().isoformat()
    return Response(
        content=document.model_dump_json(),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="backlotter-export-{day}.json"',
            "Cache-Control": "no-store",
        },
    )
