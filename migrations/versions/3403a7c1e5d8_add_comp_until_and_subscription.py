"""add app.user.comp_until and app.subscription (NEU-3403)

SB-10 of the Subscription & Billing spec: `entitled_until` becomes the later of an admin's comp
and what the account has paid for, so each side gets a column of its own. Every `entitled_until`
there is today was set by an admin, so each is copied into `comp_until`, lapsed ones included,
and no account's access changes. `app.subscription` starts empty: nothing calls Stripe yet.

Expand-only: the outgoing container reads and writes `entitled_until` alone and is unaffected.
A comp it gives or ends after this has run is missing from `comp_until`, though, so the two are
compared once it is gone (`entitled_until IS DISTINCT FROM comp_until` finds no row).
The downgrade drops the column and the table; `entitled_until` keeps its last derived value.

Revision ID: 3403a7c1e5d8
Revises: 5c4ccb54d9dd
Create Date: 2026-12-28 18:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3403a7c1e5d8"
down_revision = "5c4ccb54d9dd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("comp_until", sa.DateTime(timezone=True), nullable=True),
        schema="app",
    )
    op.execute(
        'UPDATE app."user" SET comp_until = entitled_until WHERE entitled_until IS NOT NULL'
    )
    op.create_table(
        "subscription",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("stripe_customer_id", sa.Text(), nullable=False),
        sa.Column("stripe_subscription_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("plan", sa.Text(), nullable=False),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "cancel_at_period_end", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("trial_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("past_due_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("plan IN ('monthly', 'annual')", name="ck_subscription_plan"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app.user.id"], name="fk_subscription_user_id", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("stripe_subscription_id", name="uq_subscription_stripe_subscription_id"),
        sa.UniqueConstraint("user_id", name="uq_subscription_user_id"),
        schema="app",
    )


def downgrade() -> None:
    op.drop_table("subscription", schema="app")
    op.drop_column("user", "comp_until", schema="app")
