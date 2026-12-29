"""add app.subscription's renewal notice columns (NEU-3420)

`renewal_notice_for` is the period end a subscriber was last sent a notice for. `started_at` and
`unit_amount` mirror Stripe's start date and price, which the notice needs; the next reconcile
fills them on a row that is already there. Expand-only: three nullable columns that the outgoing
image neither reads nor writes.

Revision ID: 3420c5a9e7b2
Revises: 3409b2d8f6a1
Create Date: 2026-12-29 18:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3420c5a9e7b2"
down_revision = "3409b2d8f6a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "subscription",
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        schema="app",
    )
    op.add_column(
        "subscription", sa.Column("unit_amount", sa.Integer(), nullable=True), schema="app"
    )
    op.add_column(
        "subscription",
        sa.Column("renewal_notice_for", sa.DateTime(timezone=True), nullable=True),
        schema="app",
    )


def downgrade() -> None:
    op.drop_column("subscription", "renewal_notice_for", schema="app")
    op.drop_column("subscription", "unit_amount", schema="app")
    op.drop_column("subscription", "started_at", schema="app")
