"""add news.story.link_reopened (NEU-3057)

ADR-0036: the verdict the daily link run's recheck took back when it reopened a rejection whose
candidates had gained a film, kept beside the new verdict so a story judged twice says so.

Expand-only: one nullable column, so the outgoing container reads and writes stories unchanged.
No backfill: no story has been reopened before this ships. The downgrade drops the column and
what it recorded; the reopened stories keep their new verdicts.

Revision ID: 5c4ccb54d9dd
Revises: 9f592dc703f6
Create Date: 2026-12-16 17:09:34.268970+00:00

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "5c4ccb54d9dd"
down_revision = "9f592dc703f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "story",
        sa.Column("link_reopened", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="news",
    )


def downgrade() -> None:
    op.drop_column("story", "link_reopened", schema="news")
