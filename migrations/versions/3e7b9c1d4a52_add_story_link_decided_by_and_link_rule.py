"""add news.story.link_decided_by and link_rule (NEU-2951)

Rule-verdicts spec §4.8: who reached each link verdict, `rule` or `model`, and the rule's
verdict as `decide` returned it. `link_decided_by` is check-constrained to those two values by
`ck_story_link_decided_by`, named to match the model.

Expand-only: two nullable columns and a constraint that a NULL satisfies, so the outgoing
container reads and writes stories unchanged. No backfill: every story decided before this
ships keeps both columns NULL. The downgrade drops them and what they recorded.

Revision ID: 3e7b9c1d4a52
Revises: f4d33ff90869
Create Date: 2026-12-11 17:00:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "3e7b9c1d4a52"
down_revision = "f4d33ff90869"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("story", sa.Column("link_decided_by", sa.Text(), nullable=True), schema="news")
    op.add_column(
        "story",
        sa.Column("link_rule", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="news",
    )
    op.create_check_constraint(
        "ck_story_link_decided_by",
        "story",
        "link_decided_by IN ('rule', 'model')",
        schema="news",
    )


def downgrade() -> None:
    op.drop_constraint("ck_story_link_decided_by", "story", schema="news", type_="check")
    op.drop_column("story", "link_rule", schema="news")
    op.drop_column("story", "link_decided_by", schema="news")
