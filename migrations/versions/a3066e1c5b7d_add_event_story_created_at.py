"""add news.event_story.created_at (NEU-3066)

When a story joined an event. The notify pass reads it to queue a follower-only card — an
unreported studio or franchise change — for the film's followers once a trade first reports it
(spec D-4).

Added nullable, filled, then given its default and NOT NULL. Adding it with the default first
would stamp every existing row as joined at migration time, and the next notify run would mail
old cards. Old rows take `story.linked_at`, falling back to the event's `created_at` where the
story has none.

Expand-only: the outgoing container never names the column, and the default covers its inserts
once the column is NOT NULL.

Revision ID: a3066e1c5b7d
Revises: 9f592dc703f6
Create Date: 2026-12-16 23:59:00.000000+00:00

"""

import sqlalchemy as sa
from alembic import op


revision = "a3066e1c5b7d"
down_revision = "9f592dc703f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "event_story",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        schema="news",
    )
    op.execute(
        """
        UPDATE news.event_story AS es
        SET created_at = COALESCE(s.linked_at, e.created_at)
        FROM news.event AS e, news.story AS s
        WHERE e.id = es.event_id AND s.id = es.story_id
        """
    )
    op.alter_column(
        "event_story",
        "created_at",
        server_default=sa.text("now()"),
        nullable=False,
        schema="news",
    )


def downgrade() -> None:
    op.drop_column("event_story", "created_at", schema="news")
