"""`/me/settings`: the digest cadence and the calendar token (D-33, D-34), open to every
signed-in account (FT-2).

A free account reads and writes its settings, with the two locked features held back. Its
`ical_token` is answered as `null`, so the feed's address is not handed out while the feed is
locked, and the rotation, which is wholly that feature, keeps `require_entitled()`. And it may
set the digest to `weekly` or `off` but not `daily` (FT-11): that one refusal depends on the
body, so it is `settings_service.update`'s and not a dependency's.

Authentication is applied once at the router so a route added later cannot forget it; cookie
session plus CSRF on the writes. The settings row is created lazily for whoever asks first, a
free account included, and D-40 keeps it (token included) when an account stops being
entitled."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import UserSettingsOut, UserSettingsUpdateRequest
from upmovies.app.entitlements import is_entitled, require_entitled
from upmovies.app.errors import EntitlementRequired
from upmovies.app.models import User, UserSettings
from upmovies.app.services import settings_service
from upmovies.deps import get_current_user, get_session, require_csrf

entitled = require_entitled()

router = APIRouter(prefix="/me/settings", tags=["me"], dependencies=[Depends(get_current_user)])


def _to_out(row: UserSettings, user: User) -> UserSettingsOut:
    """The settings as their owner may see them: a free account's `ical_token` is `null`.

    Withheld here and kept in the row (D-40), so the address an account subscribed a calendar
    to works again, unchanged, the moment it is entitled again."""
    out = UserSettingsOut.model_validate(row)
    if not is_entitled(user):
        out.ical_token = None
    return out


@router.get("", response_model=UserSettingsOut)
async def get_settings(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> UserSettingsOut:
    """This user's settings, creating the defaults row on the first read (D-33)."""
    row = await settings_service.get_or_create(db, user=user)
    return _to_out(row, user)


@router.patch("", response_model=UserSettingsOut, dependencies=[Depends(require_csrf)])
async def update_settings(
    payload: UserSettingsUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> UserSettingsOut:
    """Write the digest cadence, creating the row on a first touch. A body without one is a
    `422` from the request model. `daily` from a free account is `403 entitlement_required`
    (FT-11), and nothing is written."""
    try:
        row = await settings_service.update(db, user=user, digest_cadence=payload.digest_cadence)
    except EntitlementRequired:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="entitlement_required"
        ) from None
    return _to_out(row, user)


@router.post(
    "/ical-token/rotate",
    response_model=UserSettingsOut,
    # The gate before the CSRF check, as it was when the router applied it.
    dependencies=[Depends(entitled), Depends(require_csrf)],
)
async def rotate_ical_token(
    user: User = Depends(entitled),
    db: AsyncSession = Depends(get_session),
) -> UserSettingsOut:
    """Issue a new calendar token, breaking every calendar subscribed to the old URL (D-34).

    A POST rather than a PATCH of `ical_token`: the caller does not choose the new value, and
    the old one cannot be got back. 200 with the whole settings row, so the panel that rendered
    the old URL can redraw from one response."""
    row = await settings_service.rotate_ical_token(db, user=user)
    return _to_out(row, user)
