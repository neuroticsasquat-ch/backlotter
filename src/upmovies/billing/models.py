from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from upmovies.db import Base


class Subscription(Base):
    """Our mirror of an account's Stripe subscription (SB-10): one row per account, kept after
    the subscription ends, which is how a second trial is refused (SB-4).

    `status` is Stripe's own word for it and is not check-constrained: the set is Stripe's to
    extend, and a refused write here would lose the update that carried the new word.

    `paid_until` is the one column access depends on: the paid side of `app.user.entitled_until`,
    which `entitlement_service.recompute` derives. NULL is a subscription that has never given
    access, such as one whose first payment is still incomplete.

    Every constraint is named, so `tests/integration/test_migrations.py` can hold the migration
    to this model by name."""

    __tablename__ = "subscription"
    __table_args__ = (
        CheckConstraint("plan IN ('monthly', 'annual')", name="ck_subscription_plan"),
        UniqueConstraint("user_id", name="uq_subscription_user_id"),
        UniqueConstraint("stripe_subscription_id", name="uq_subscription_stripe_subscription_id"),
        {"schema": "app"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("app.user.id", ondelete="CASCADE", name="fk_subscription_user_id"),
        nullable=False,
    )
    stripe_customer_id: Mapped[str] = mapped_column(Text, nullable=False)
    # The account's other Stripe customers, which the purge deletes with this one (SB-13). Each
    # Checkout makes a new customer, so a replaced subscription and an undone purchase each leave
    # one. Assign a new list: a change made in place is not saved.
    other_stripe_customer_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    stripe_subscription_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    plan: Mapped[str] = mapped_column(Text, nullable=False)
    current_period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    trial_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When the first charge of the current failure failed; the grace period runs from it (SB-11).
    past_due_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When the subscription began, its trial included, and what one paid period costs in cents
    # before tax. The renewal notice reads both. NULL on a row not read from Stripe since they
    # were added.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unit_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The period end the subscriber was last sent a renewal notice for (SB-23). Ours, not
    # Stripe's: `renewal_notice` alone writes it.
    renewal_notice_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class StripeEvent(Base):
    """A Stripe event the webhook has handled, kept so a redelivery does nothing.

    `id` is Stripe's own event ID. The row commits with what the event changed, so an event
    whose handling failed has no row and Stripe's retry is handled afresh."""

    __tablename__ = "stripe_event"
    __table_args__ = {"schema": "app"}

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
