"""`/me/billing`: the account's way into Stripe's Customer Portal, where a subscription is
managed (SB-14).

Open to every signed-in account and never behind `require_entitled()`: a subscriber whose card
failed or whose subscription ended has lost access, and the portal is where that is put right."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import StripeSessionOut
from upmovies.app.errors import NotFound
from upmovies.app.models import User
from upmovies.billing import billing_service
from upmovies.billing.gateway import StripeError, StripeGateway
from upmovies.config import Settings, get_settings
from upmovies.deps import (
    get_current_user,
    get_session,
    get_stripe,
    require_billing_enabled,
    require_csrf,
)
from upmovies.routers.billing import stripe_unavailable

router = APIRouter(
    prefix="/me/billing",
    tags=["me"],
    dependencies=[Depends(require_billing_enabled), Depends(get_current_user)],
)


@router.post("/portal", response_model=StripeSessionOut, dependencies=[Depends(require_csrf)])
async def open_portal(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    stripe: StripeGateway = Depends(get_stripe),
    settings: Settings = Depends(get_settings),
) -> StripeSessionOut:
    """The URL of a portal session for this account. `404 no_subscription` for one that has
    never had a subscription, and so has no customer in Stripe."""
    try:
        url = await billing_service.open_portal(db, stripe=stripe, user=user, settings=settings)
    except NotFound as err:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="no_subscription"
        ) from err
    except StripeError as err:
        raise stripe_unavailable(err) from err
    return StripeSessionOut(url=url)
