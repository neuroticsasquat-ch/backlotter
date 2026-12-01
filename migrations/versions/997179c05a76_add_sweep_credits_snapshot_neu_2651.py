"""add sweep credits snapshot (NEU-2651)

Spec §4.4: the enumerate phase saves each seed person's credits as it fetches them, so a sweep
that dies partway resumes instead of repeating the whole walk. `person_id` carries no foreign
key, on purpose: a seed can be a person the catalog holds no row for (NEU-1124).

Revision ID: 997179c05a76
Revises: 6e38395f7591
Create Date: 2026-12-01 04:53:38.048802+00:00

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "997179c05a76"
down_revision = "6e38395f7591"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sweep_credits_snapshot",
        sa.Column("person_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("followed", sa.Boolean(), nullable=False),
        sa.Column("attachments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("person_id"),
        schema="ingest",
    )


def downgrade() -> None:
    op.drop_table("sweep_credits_snapshot", schema="ingest")
