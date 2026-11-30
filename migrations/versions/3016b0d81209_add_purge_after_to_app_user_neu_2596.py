"""app.user.purge_after (NEU-2596)

AM-13, ADR-0030: account deletion is a pending state. `purge_after` is the instant after which
the account may be purged; NULL means it is not pending. Nullable with no default, so every
existing account comes out of the upgrade not pending, with no backfill.

The downgrade drops the column, which takes every pending account out of that state without
its owner saying so. That is the only reading an old schema with no pending state allows: it
is the request, not the purge, that the downgrade undoes.

Revision ID: 3016b0d81209
Revises: c6d0de4c3563
Create Date: 2026-11-30 01:43:08.159898+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3016b0d81209"
down_revision = "c6d0de4c3563"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("purge_after", sa.DateTime(timezone=True), nullable=True),
        schema="app",
    )


def downgrade() -> None:
    op.drop_column("user", "purge_after", schema="app")
