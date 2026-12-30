"""The one module that calls Stripe (ADR-0038, bl: Subscription & Billing §3).

No other module of the app imports `stripe`: a caller gets its errors and its object types from
here, so the suite mocks one seam. Each method is one Stripe call and holds no policy. Which
account gets a trial, what a status means for access and when to refund are `billing_service`'s
and the routes'.

The API version is the SDK's own (`stripe` pins one per major release), so upgrading the package
past a major is also an API version change, and Stripe's changelog is part of reviewing it."""

from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx
from stripe import Charge as Charge
from stripe import Event as Event
from stripe import HTTPXClient, RequestOptions, StripeClient
from stripe import Refund as Refund
from stripe import SignatureVerificationError as SignatureVerificationError
from stripe import StripeError as StripeError
from stripe import Subscription as StripeSubscription
from stripe.params import RefundCreateParams, SubscriptionCancelParams
from stripe.params.checkout import SessionCreateParams

from upmovies.config import Settings, secret_value

Plan = Literal["monthly", "annual"]

# Per attempt. The SDK's default is 80 seconds, and somebody is waiting on most of these calls:
# a buyer on the way to Checkout, or Stripe itself for the webhook's answer.
REQUEST_TIMEOUT_SECONDS = 10.0
# Retries after the first attempt, for a connection error, a 409 or a 5xx. The SDK sends one
# idempotency key for every attempt of a POST, so a retry never does the thing twice. It sends
# none for a DELETE: `cancel_subscription` says what that means for its caller.
MAX_NETWORK_RETRIES = 2

# A subscription arrives with its latest invoice and that invoice's payments, because a refund
# names the payment and Stripe leaves `payments` out unless asked.
_SUBSCRIPTION_EXPAND = ["latest_invoice.payments"]


class BillingConfigurationError(RuntimeError):
    """A setting billing needs is empty.

    Raised at boot when billing is on (`validate_billing_configuration`), and by the gateway
    when it is used without one. The second is reachable because `BILLING_ENABLED=false` boots
    with any of them empty."""


def validate_billing_configuration(settings: Settings) -> None:
    """Refuse to boot with `BILLING_ENABLED=true` and a setting it needs empty (SB-16).

    Every empty one is named at once, so the deploy that turns billing on learns of them all
    from one failed boot. `SUPPORT_EMAIL` is one: a renewal notice is not sent without it, and
    that would first show weeks after launch (NEU-3406). Off, nothing is checked: that is every
    deployment until launch."""
    if not settings.billing_enabled:
        return
    missing = [
        name
        for name, value in (
            ("STRIPE_SECRET_KEY", secret_value(settings.stripe_secret_key)),
            ("STRIPE_WEBHOOK_SECRET", secret_value(settings.stripe_webhook_secret)),
            ("STRIPE_PRICE_MONTHLY", settings.stripe_price_monthly),
            ("STRIPE_PRICE_ANNUAL", settings.stripe_price_annual),
            ("SUPPORT_EMAIL", settings.support_email),
        )
        if not value
    ]
    if missing:
        raise BillingConfigurationError(f"BILLING_ENABLED is true but unset: {', '.join(missing)}")


@dataclass(frozen=True, slots=True)
class Payment:
    """Money taken for an invoice, in cents, before any refund."""

    payment_intent_id: str
    amount: int


class StripeGateway:
    """Stripe's API, as the calls this app makes.

        async with StripeGateway(settings) as stripe:
            subscription = await stripe.retrieve_subscription("sub_123")

    Needs `STRIPE_SECRET_KEY` and not `BILLING_ENABLED`: the webhook and the reconcile work
    while selling is off. Owns a connection pool, so a process opens one and closes it.

    Every call raises `StripeError` when Stripe refuses it or cannot be reached."""

    def __init__(self, settings: Settings):
        api_key = secret_value(settings.stripe_secret_key)
        if api_key is None:
            raise BillingConfigurationError("STRIPE_SECRET_KEY is unset")
        self._settings = settings
        # `_lib` pins the SDK to httpx. Left to choose, it takes httpx2 where that is installed,
        # and `anthropic` installs it. respx patches httpx alone, so the suite would reach
        # Stripe's real host with every mock in place and unused.
        self._http = HTTPXClient(timeout=REQUEST_TIMEOUT_SECONDS, _lib=httpx)
        self._client = StripeClient(
            api_key, http_client=self._http, max_network_retries=MAX_NETWORK_RETRIES
        )

    async def __aenter__(self) -> "StripeGateway":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.close_async()

    async def create_checkout_session(
        self,
        *,
        plan: Plan,
        terms_acceptance: str,
        success_url: str,
        cancel_url: str,
        client_reference_id: str | None = None,
        customer_email: str | None = None,
        trial_days: int | None = None,
    ) -> str:
        """Open a Checkout session selling `plan`, and return the URL to send the buyer to.

        Always collects a billing address, which the US-only check reads (SB-9), and always
        calculates tax. Without `trial_days` the first charge is immediate.

        The buyer cannot pay without ticking a checkbox that reads `terms_acceptance`, in
        Stripe's Markdown. Stripe requires the account to have a terms of service URL for that
        (NEU-3440)."""
        params: SessionCreateParams = {
            "mode": "subscription",
            "line_items": [{"price": self._price_for(plan), "quantity": 1}],
            "billing_address_collection": "required",
            "automatic_tax": {"enabled": True},
            "consent_collection": {"terms_of_service": "required"},
            "custom_text": {"terms_of_service_acceptance": {"message": terms_acceptance}},
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        if client_reference_id is not None:
            params["client_reference_id"] = client_reference_id
        if customer_email is not None:
            params["customer_email"] = customer_email
        if trial_days is not None:
            params["subscription_data"] = {"trial_period_days": trial_days}
        session = await _without_sdk_frames(self._client.v1.checkout.sessions.create_async(params))
        # Optional in the SDK's type because an expired or embedded session has none. A hosted
        # one just created always has it.
        if session.url is None:
            raise StripeError(f"checkout session {session.id} came back without a URL")
        return session.url

    async def create_portal_session(self, *, customer_id: str, return_url: str) -> str:
        """Open a Customer Portal session, and return the URL to send the subscriber to."""
        session = await _without_sdk_frames(
            self._client.v1.billing_portal.sessions.create_async(
                {"customer": customer_id, "return_url": return_url}
            )
        )
        return session.url

    async def retrieve_subscription(self, subscription_id: str) -> StripeSubscription:
        return await _without_sdk_frames(
            self._client.v1.subscriptions.retrieve_async(
                subscription_id, {"expand": _SUBSCRIPTION_EXPAND}
            )
        )

    async def retrieve_charge(self, charge_id: str) -> Charge:
        return await _without_sdk_frames(self._client.v1.charges.retrieve_async(charge_id))

    async def latest_payment_intent_id(self, subscription_id: str) -> str | None:
        """The payment that last took money for the subscription; None before the first charge.

        Not `latest_invoice`'s: that can be a renewal whose charge failed, or a zero invoice
        from a trial or a plan switch, and the money is then on an earlier one."""
        payments = await self.list_payments(subscription_id)
        return payments[0].payment_intent_id if payments else None

    async def list_payments(self, subscription_id: str) -> list[Payment]:
        """The payments that took money for the subscription, newest first."""
        invoices = await _without_sdk_frames(
            self._client.v1.invoices.list_async(
                {
                    "subscription": subscription_id,
                    "status": "paid",
                    # Newest first, and one page: the most Stripe gives. A switch from annual to
                    # monthly leaves a credit that pays for months of zero invoices.
                    "limit": 100,
                    "expand": ["data.payments"],
                }
            )
        )
        payments = []
        for invoice in invoices.data:
            if invoice.amount_paid == 0 or invoice.payments is None:
                continue
            for payment in invoice.payments.data:
                # Another type (an invoice marked paid by hand) has no `payment_intent` to read.
                if payment.status != "paid" or payment.payment.type != "payment_intent":
                    continue
                if payment.payment.payment_intent is not None:
                    payments.append(
                        Payment(
                            expandable_id(payment.payment.payment_intent), payment.amount_paid or 0
                        )
                    )
        return payments

    async def cancel_subscription(
        self, subscription_id: str, *, prorate: bool, comment: str | None = None
    ) -> StripeSubscription:
        """End the subscription now, and return it as it stands afterwards.

        `prorate` credits the unused part of the paid period on a final invoice. It returns no
        money: Stripe refunds nothing on its own, and `refund` is the call that does.

        The credit is given whether or not the period was paid for, so ask for it only when the
        period's invoice is. The final invoice should then be `latest_invoice`, its total the
        credit as a negative amount.

        `comment` stays on the subscription, as `cancellation_details.comment`.

        A `StripeError` does not prove the subscription is still live: when the answer to a
        cancel is lost, the retry is refused because the first attempt worked. Retrieve it to
        find out."""
        params: SubscriptionCancelParams = {
            "prorate": prorate,
            "invoice_now": prorate,
            "expand": _SUBSCRIPTION_EXPAND,
        }
        if comment is not None:
            params["cancellation_details"] = {"comment": comment}
        return await _without_sdk_frames(
            self._client.v1.subscriptions.cancel_async(subscription_id, params)
        )

    async def refund(
        self,
        *,
        payment_intent_id: str,
        idempotency_key: str | None = None,
        amount: int | None = None,
        metadata: dict[str, str] | None = None,
    ) -> Refund:
        """Return `amount` cents of a payment to the card, or all of what is left of it.

        A caller that may run again must not refund twice: Stripe redelivers a webhook that
        failed, and a second partial refund is one Stripe would accept. It can name a key, which
        within 24 hours answers with the first call's answer, an error included. Or it can mark
        the refund with `metadata` and look for it with `list_refunds` first. Without a key the
        SDK makes one, for this call's own retries."""
        params: RefundCreateParams = {"payment_intent": payment_intent_id}
        if amount is not None:
            params["amount"] = amount
        if metadata is not None:
            params["metadata"] = metadata
        options: RequestOptions = {}
        if idempotency_key is not None:
            options["idempotency_key"] = idempotency_key
        return await _without_sdk_frames(self._client.v1.refunds.create_async(params, options))

    async def list_refunds(self, payment_intent_id: str) -> list[Refund]:
        """Every refund of a payment, newest first, those that failed included."""
        refunds = await _without_sdk_frames(
            self._client.v1.refunds.list_async({"payment_intent": payment_intent_id, "limit": 100})
        )
        return refunds.data

    async def delete_customer(self, customer_id: str) -> None:
        """Delete the customer for good. Stripe cancels any subscription it still has."""
        await _without_sdk_frames(self._client.v1.customers.delete_async(customer_id))

    def verify_webhook(self, payload: bytes, signature: str | None) -> Event:
        """The event in a webhook request, once its `Stripe-Signature` header is shown to be
        Stripe's over exactly these bytes, within the last five minutes.

        Raises `SignatureVerificationError` for anything Stripe did not sign. It is a
        `StripeError`, so catch it first, and never answer or log its message: the SDK can put
        the secret's length and last four characters in it."""
        secret = secret_value(self._settings.stripe_webhook_secret)
        if secret is None:
            raise BillingConfigurationError("STRIPE_WEBHOOK_SECRET is unset")
        # The SDK compares the header as text, which raises `TypeError` for a non-ASCII one,
        # and decodes the body before it checks anything. Both are the sender's doing.
        if signature is not None and not signature.isascii():
            raise SignatureVerificationError("the signature header is not ASCII", signature)
        try:
            payload.decode()
        except UnicodeDecodeError as exc:
            raise SignatureVerificationError("the body is not UTF-8", signature) from exc
        return self._client.construct_event(payload, signature, secret)

    def _price_for(self, plan: Plan) -> str:
        price = (
            self._settings.stripe_price_monthly
            if plan == "monthly"
            else self._settings.stripe_price_annual
        )
        if not price:
            raise BillingConfigurationError(f"STRIPE_PRICE_{plan.upper()} is unset")
        return price


@asynccontextmanager
async def open_stripe(settings: Settings) -> AsyncIterator[StripeGateway | None]:
    """The process's Stripe gateway, or None without a key. Asks for the key and not for
    `BILLING_ENABLED`: the webhook, a deletion and the purge work while selling is off (SB-16)."""
    if secret_value(settings.stripe_secret_key) is None:
        yield None
        return
    async with StripeGateway(settings) as stripe:
        yield stripe


class _HasId(Protocol):
    @property
    def id(self) -> str: ...


def expandable_id(ref: str | _HasId) -> str:
    """The ID in a field Stripe sends as an ID, or as the whole object when expanded."""
    return ref if isinstance(ref, str) else ref.id


async def _without_sdk_frames[T](call: Awaitable[T]) -> T:
    """Await a Stripe call, and drop the SDK's frames from any error it raises.

    Those frames hold the secret key, in the clear and inside dicts, where the event scrubber
    does not look: reported as they are, one connection error would put the live key in
    Bugsink (NEU-3008). `from None` drops the httpx error underneath, whose traceback has the
    same frames; the Stripe error's message names its type."""
    try:
        return await call
    except StripeError as exc:
        raise exc.with_traceback(None) from None
