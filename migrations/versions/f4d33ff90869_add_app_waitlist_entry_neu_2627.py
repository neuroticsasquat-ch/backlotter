"""add app.waitlist_entry (NEU-2627)

WL-7 of the Invite-Only Signup & Waitlist spec: one table for everyone waiting to be told that
subscriptions open. An entry is bare (a visitor's `email`) or held by an account (`user_id`),
never both, which `ck_waitlist_entry_one_holder` enforces. `user_id` cascades, so a purged
account takes its entry with it. Every constraint is named to match the model.

A new, empty table: nothing to backfill. The downgrade drops it and every entry with it.

Revision ID: f4d33ff90869
Revises: 9d30712a4e99
Create Date: 2026-12-02 23:22:28.461066+00:00

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "f4d33ff90869"
down_revision = "9d30712a4e99"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "waitlist_entry",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=True),
        sa.Column("user_id", sa.UUID(), nullable=True),
        sa.Column("remove_token", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "(email IS NULL) <> (user_id IS NULL)", name="ck_waitlist_entry_one_holder"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app.user.id"], name="fk_waitlist_entry_user_id", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="uq_waitlist_entry_email"),
        sa.UniqueConstraint("remove_token", name="uq_waitlist_entry_remove_token"),
        sa.UniqueConstraint("user_id", name="uq_waitlist_entry_user_id"),
        schema="app",
    )


def downgrade() -> None:
    op.drop_table("waitlist_entry", schema="app")
