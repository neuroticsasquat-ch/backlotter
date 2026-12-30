"""add app.subscription.other_stripe_customer_ids (NEU-3443)

The Stripe customers of an account's replaced and undone purchases, which the purge deletes along
with the current one. Expand-only: the outgoing image never names the column, and a row it
inserts gets the empty default.

Revision ID: 3443d1f7b9c4
Revises: 3420c5a9e7b2
Create Date: 2026-12-30 19:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "3443d1f7b9c4"
down_revision = "3420c5a9e7b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "subscription",
        sa.Column(
            "other_stripe_customer_ids",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        schema="app",
    )


def downgrade() -> None:
    op.drop_column("subscription", "other_stripe_customer_ids", schema="app")
