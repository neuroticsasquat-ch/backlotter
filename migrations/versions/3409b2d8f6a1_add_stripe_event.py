"""add app.stripe_event (NEU-3409)

The Stripe events the webhook has handled, by Stripe's own ID, so a redelivery does nothing.
Expand-only: a new table that the outgoing image never reads.

Revision ID: 3409b2d8f6a1
Revises: 3403a7c1e5d8
Create Date: 2026-12-29 06:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3409b2d8f6a1"
down_revision = "3403a7c1e5d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stripe_event",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="app",
    )


def downgrade() -> None:
    op.drop_table("stripe_event", schema="app")
