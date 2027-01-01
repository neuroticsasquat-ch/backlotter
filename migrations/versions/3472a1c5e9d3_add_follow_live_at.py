"""add app.follow.live_at (NEU-3472)

When a follow was made, or last made live: the one thing stored about which of a free account's
follows are live (FT-6, ADR-0039 decision 5). Every existing row takes its `created_at`, so the
order the rule reads is the order the follows were made in. Expand-only: the outgoing image
neither reads nor writes the column, and a follow it makes takes the default, which is the same
`now()` as its `created_at`.

Revision ID: 3472a1c5e9d3
Revises: 3407e4c9a1f6
Create Date: 2027-01-01 18:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3472a1c5e9d3"
down_revision = "3407e4c9a1f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "follow",
        sa.Column(
            "live_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        schema="app",
    )
    op.execute("UPDATE app.follow SET live_at = created_at")


def downgrade() -> None:
    op.drop_column("follow", "live_at", schema="app")
