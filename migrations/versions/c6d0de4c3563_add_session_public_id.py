"""app.session.public_id (NEU-2595)

AM-5: a session's primary key is the raw cookie value, so no response may carry it. Every
session gets a public handle instead — a UUID, unique, NOT NULL — and that is the only session
identifier `/me/sessions` answers with or accepts.

The server default `gen_random_uuid()` (core since Postgres 13) **fills every existing row** as
the column is added, so the column goes in NOT NULL in one step, with no backfill pass.

The unique constraint is named as Postgres would name it (`<table>_<column>_key`), which is
what `create_all` gives the model's `unique=True` — the migration test compares the two by name.

The downgrade drops the constraint and the column. Nothing outside this column refers to a
`public_id`, so no other row is left dangling.

Revision ID: c6d0de4c3563
Revises: db8b0b085ebf
Create Date: 2026-11-30 00:41:32.254008+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "c6d0de4c3563"
down_revision = "db8b0b085ebf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "session",
        sa.Column(
            "public_id",
            sa.UUID(),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        schema="app",
    )
    op.create_unique_constraint("session_public_id_key", "session", ["public_id"], schema="app")


def downgrade() -> None:
    op.drop_constraint("session_public_id_key", "session", schema="app", type_="unique")
    op.drop_column("session", "public_id", schema="app")
