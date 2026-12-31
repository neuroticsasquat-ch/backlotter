"""add app.waitlist_entry.launch_notice_sent_at (NEU-3407)

When the entry's launch notice was dealt with, which keeps a second send from mailing it again and
starts the 30 days the waitlist has left. Expand-only: a nullable column that the outgoing image
neither reads nor writes.

Revision ID: 3407e4c9a1f6
Revises: 3443d1f7b9c4
Create Date: 2026-12-31 03:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3407e4c9a1f6"
down_revision = "3443d1f7b9c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "waitlist_entry",
        sa.Column("launch_notice_sent_at", sa.DateTime(timezone=True), nullable=True),
        schema="app",
    )


def downgrade() -> None:
    op.drop_column("waitlist_entry", "launch_notice_sent_at", schema="app")
