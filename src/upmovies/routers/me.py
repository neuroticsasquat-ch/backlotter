import logging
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
from upmovies.app.entitlements import require_entitled
from upmovies.app.errors import InvalidCredentials
from upmovies.app.models import User
from upmovies.app.rate_limit import rate_limit
from upmovies.app.services import account_service, deletion_service, export_service
from upmovies.auth_cookies import clear_auth_cookies
from upmovies.authed_user import authed_user_out
from upmovies.billing.gateway import BillingConfigurationError, StripeError, StripeGateway
from upmovies.config import Settings, get_settings
from upmovies.deps import (
    get_current_user,
    get_mailer,
    get_optional_stripe,
    get_session,
    require_csrf,
)
from upmovies.mail import Mailer

logger = logging.getLogger(__name__)

router = APIRouter(tags=["me"])

entitled = require_entitled()


def _held_csrf_token(request: Request, settings: Settings) -> str:
    """The CSRF token the caller already holds: these routes do not rotate it."""
    return request.cookies.get(settings.csrf_cookie_name, "")


@router.get("/me", response_model=AuthedUserOut)
async def me(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> AuthedUserOut:
    return await authed_user_out(
        db,
        user,
        csrf_token=_held_csrf_token(request, settings),
        free_follow_limit=settings.free_follow_limit,
    )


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
    return await authed_user_out(
        db,
        user,
        csrf_token=_held_csrf_token(request, settings),
        free_follow_limit=settings.free_follow_limit,
    )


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
    accounts only (FT-29): a free account that walks `/welcome` meets the import step as a
    locked feature, so it has not finished, and it is sent there once more at its first sign-in
    after it becomes entitled (IO-10), when the import is open to it.

    Idempotent: a second call leaves the first date in place and still answers 200. The answer
    carries the CSRF token the caller already holds, as `PATCH /me` does, so the frontend can
    write it straight into its `["me"]` query. No rate limit, as `PATCH /me` has none."""
    user = await account_service.complete_onboarding(db, user=user)
    return await authed_user_out(
        db,
        user,
        csrf_token=_held_csrf_token(request, settings),
        free_follow_limit=settings.free_follow_limit,
    )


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
    stripe: StripeGateway | None = Depends(get_optional_stripe),
    mailer: Mailer = Depends(get_mailer),
    settings: Settings = Depends(get_settings),
) -> DeletionRequestedOut:
    """Ask for this account to be deleted, password-confirmed (AM-14, ADR-0030). Removes
    nothing it owns: the account goes pending deletion until the returned date, every session is
    dropped, and the auth cookies are cleared as logout clears them. The owner restores it by
    signing in before then, and the account's address is told so (AM-19). No last-admin guard
    (AM-24): an admin has the same 14 days.

    A subscription is cancelled at once and its unused part refunded (SB-13). If Stripe fails, the
    answer is `502 stripe_unavailable` and the account is not pending; asking again is safe."""
    user_id = user.id
    try:
        purge_after = await deletion_service.request_deletion(
            db,
            user=user,
            password=payload.password,
            stripe=stripe,
            mailer=mailer,
            settings=settings,
        )
    except InvalidCredentials as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials"
        ) from err
    except StripeError as err:
        # A warning, as in `routers.billing.stripe_unavailable`: the raised 5xx is reported.
        logger.warning("deletion of user_id=%s refused, stripe failed: %s", user_id, err)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="stripe_unavailable"
        ) from err
    except BillingConfigurationError as err:
        logger.error("deletion of user_id=%s refused: %s", user_id, err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="billing_unconfigured"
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
