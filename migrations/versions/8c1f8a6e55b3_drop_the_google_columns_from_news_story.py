"""drop the google columns from news.story (NEU-2687)

ADR-0032, spec AF-16: with no Google News story fetched (NEU-2681) and the old ones deleted
(NEU-2682), the redirect decoder is removed, and with it the columns that tracked it:
`resolved_url`, `resolve_state` (and `ck_story_resolve_state`), `resolve_attempts`, and
`outlet`, the publisher name only Google stories carried. A story's link is its `url` and its
label its `source`, the feed's name.

The drop ships in the same deploy as the code, a recorded exception to ADR-0031's
add-first-remove-later rule (spec D-2687.7). `select(Story)` names every mapped column, so
the outgoing API container fails story reads for the seconds between this upgrade and the
traffic swap; the merge is made when no scheduled run is live.

The downgrade re-adds the columns as they were, and the constraint under its name. Their
values are not restored.

Revision ID: 8c1f8a6e55b3
Revises: ee5acb1fa680
Create Date: 2026-12-02 05:58:38.318643+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "8c1f8a6e55b3"
down_revision = "ee5acb1fa680"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_story_resolve_state", "story", schema="news", type_="check")
    op.drop_column("story", "resolve_attempts", schema="news")
    op.drop_column("story", "resolve_state", schema="news")
    op.drop_column("story", "resolved_url", schema="news")
    op.drop_column("story", "outlet", schema="news")


def downgrade() -> None:
    op.add_column("story", sa.Column("outlet", sa.Text(), nullable=True), schema="news")
    op.add_column("story", sa.Column("resolved_url", sa.Text(), nullable=True), schema="news")
    op.add_column(
        "story",
        sa.Column("resolve_state", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        schema="news",
    )
    op.add_column(
        "story",
        sa.Column("resolve_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        schema="news",
    )
    op.create_check_constraint(
        "ck_story_resolve_state",
        "story",
        "resolve_state IN ('none', 'pending', 'resolved', 'failed')",
        schema="news",
    )
