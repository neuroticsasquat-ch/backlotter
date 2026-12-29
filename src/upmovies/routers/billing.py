"""`/billing`: Stripe's webhook (bl: Subscription & Billing §3)."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.billing import billing_service
from upmovies.billing.gateway import (
    BillingConfigurationError,
    SignatureVerificationError,
    StripeGateway,
)
from upmovies.config import Settings, get_settings
from upmovies.deps import get_session, get_stripe

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/billing", tags=["billing"])


@router.post("/webhook")
async def webhook(
    request: Request,
    db: AsyncSession = Depends(get_session),
    stripe: StripeGateway | None = Depends(get_stripe),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Take an event from Stripe. The signature over the raw body is the whole credential, so
    there is no session, no CSRF check and no rate-limit bucket: Stripe sends from a few shared
    addresses, and a refused event is one it has to send again.

    200 means "do not send this again": handled, handled before, or of a type nothing here
    reads. Anything raised is a 500, and Stripe retries for three days."""
    if stripe is None:
        # Returned, not raised: Sentry reports a raised 5xx, and anyone can post here.
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "billing_unconfigured"},
        )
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
        db, stripe=stripe, event=event, grace_days=settings.billing_grace_days
    )
    return Response(status_code=status.HTTP_200_OK)
