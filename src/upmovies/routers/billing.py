"""`/billing`: opening a Checkout session, and Stripe's webhook (bl: Subscription & Billing §3)."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import CheckoutRequest, StripeSessionOut
from upmovies.app.errors import AlreadySubscribed
from upmovies.app.models import User
from upmovies.app.rate_limit import rate_limit
from upmovies.app.verification import require_verified
from upmovies.billing import billing_service
from upmovies.billing.gateway import (
    BillingConfigurationError,
    SignatureVerificationError,
    StripeError,
    StripeGateway,
)
from upmovies.config import Settings, get_settings
from upmovies.deps import (
    get_mailer,
    get_session,
    get_stripe,
    require_billing_enabled,
    require_csrf,
)
from upmovies.mail import Mailer

logger = logging.getLogger(__name__)

verified = require_verified()

router = APIRouter(prefix="/billing", tags=["billing"])


def stripe_unavailable(err: StripeError) -> HTTPException:
    """The answer when Stripe refuses to open a session or cannot be reached. Raise it `from`
    the error. Not left to be a 500: that is answered outside the CORS middleware, so the page
    could not read it.

    A warning and not an error, because the SDK already reports a raised 5xx to Bugsink, with
    its cause, and an error here would be a second event for one failure."""
    logger.warning("stripe refused a session or was unreachable: %s", err)
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="stripe_unavailable"
    )


@router.post(
    "/checkout",
    response_model=StripeSessionOut,
    # In this order, so that a caller with no session is told so, and not that its token is missing.
    dependencies=[
        Depends(require_billing_enabled),
        Depends(rate_limit("checkout")),
        Depends(verified),
        Depends(require_csrf),
    ],
)
async def checkout(
    payload: CheckoutRequest,
    user: User = Depends(verified),
    db: AsyncSession = Depends(get_session),
    stripe: StripeGateway = Depends(get_stripe),
    settings: Settings = Depends(get_settings),
) -> StripeSessionOut:
    """The URL of a Checkout session for a plan, for a signed-in account with a verified address
    and nobody else (FT-13), so that a purchase always has an account its buyer can sign in to.
    `409 already_subscribed` for one whose subscription has not ended."""
    try:
        url = await billing_service.open_checkout(
            db, stripe=stripe, user=user, plan=payload.plan, settings=settings
        )
    except AlreadySubscribed as err:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="already_subscribed"
        ) from err
    except StripeError as err:
        raise stripe_unavailable(err) from err
    return StripeSessionOut(url=url)


@router.post("/webhook")
async def webhook(
    request: Request,
    db: AsyncSession = Depends(get_session),
    stripe: StripeGateway = Depends(get_stripe),
    mailer: Mailer = Depends(get_mailer),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Take an event from Stripe. The signature over the raw body is the whole credential, so
    there is no session, no CSRF check and no rate-limit bucket: Stripe sends from a few shared
    addresses, and a refused event is one it has to send again.

    200 means "do not send this again": handled, handled before, or of a type nothing here
    reads. Anything raised is a 500, and Stripe retries for three days."""
    try:
        event = stripe.verify_webhook(await request.body(), request.headers.get("Stripe-Signature"))
    except SignatureVerificationError:
        # `from None`: the SDK can put part of the secret in its message.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_signature"
        ) from None
    except BillingConfigurationError as err:
        logger.error("stripe webhook refused: %s", err)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="billing_unconfigured"
        ) from err
    await billing_service.handle_event(
        db, stripe=stripe, event=event, mailer=mailer, settings=settings
    )
    return Response(status_code=status.HTTP_200_OK)
