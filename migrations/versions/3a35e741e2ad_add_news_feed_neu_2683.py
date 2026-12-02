"""add news feed (NEU-2683)

ADR-0032, spec AF-1 to AF-3: the trade feeds move from the `news/feeds.py` tuple into
`news.feed`, a table an admin manages, and each story points at its feed through
`news.story.feed_id`.

The upgrade seeds today's 8 feeds. Their names and URLs are literals copied from
`news/feeds.py` as it stood, not imported from application code, so this revision means the
same thing after that module is gone. It then backfills `story.feed_id` by
`story.source = feed.name`; a story no feed name claims keeps a null `feed_id`.

A feed is seeded disabled when `news.source_domain` holds `admin_override = 'block'` for its
publisher domain, so removing the source-quality gate later cannot quietly un-block a feed.
The domain per feed is a literal below, in the gate's normalized form.

Revision ID: 3a35e741e2ad
Revises: 997179c05a76
Create Date: 2026-12-02 03:32:41.639552+00:00

"""

import sqlalchemy as sa
from alembic import op

revision = "3a35e741e2ad"
down_revision = "997179c05a76"
branch_labels = None
depends_on = None

# (name, url, publisher domain), as `news/feeds.py::FEED_SOURCES` held them.
_SEED_FEEDS = (
    ("Deadline", "https://deadline.com/v/film/feed/", "deadline.com"),
    ("Variety", "https://variety.com/v/film/feed/", "variety.com"),
    (
        "The Hollywood Reporter",
        "https://www.hollywoodreporter.com/c/movies/feed/",
        "hollywoodreporter.com",
    ),
    ("ScreenRant", "https://screenrant.com/feed/", "screenrant.com"),
    ("IndieWire", "https://www.indiewire.com/c/news/feed/", "indiewire.com"),
    ("Filmmaker Magazine", "https://filmmakermagazine.com/feed/", "filmmakermagazine.com"),
    ("The Wrap", "https://www.thewrap.com/creative-content/movies/feed/", "thewrap.com"),
    ("Screen Daily", "https://www.screendaily.com/45187.rss", "screendaily.com"),
)


def upgrade() -> None:
    op.create_table(
        "feed",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fetch_status", sa.Text(), nullable=True),
        sa.Column("last_fetch_error", sa.Text(), nullable=True),
        sa.Column("last_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "last_fetch_status IN ('ok', 'failed')", name="ck_feed_last_fetch_status"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_feed_name"),
        sa.UniqueConstraint("url", name="uq_feed_url"),
        schema="news",
    )
    op.add_column("story", sa.Column("feed_id", sa.UUID(), nullable=True), schema="news")
    op.create_index("ix_story_feed_id", "story", ["feed_id"], unique=False, schema="news")
    # Named as Postgres names it by default, which is what `create_all` gets from the model's
    # unnamed FK, so the parity test sees one constraint and the downgrade can name it.
    op.create_foreign_key(
        "story_feed_id_fkey",
        "story",
        "feed",
        ["feed_id"],
        ["id"],
        source_schema="news",
        referent_schema="news",
        ondelete="RESTRICT",
    )

    seed = sa.text(
        """
        INSERT INTO news.feed (name, url, enabled)
        VALUES (
            :name,
            :url,
            NOT EXISTS (
                SELECT 1 FROM news.source_domain
                WHERE domain = :domain AND admin_override = 'block'
            )
        )
        """
    )
    for name, url, domain in _SEED_FEEDS:
        op.execute(seed.bindparams(name=name, url=url, domain=domain))

    op.execute(
        """
        UPDATE news.story AS s
        SET feed_id = f.id
        FROM news.feed AS f
        WHERE s.source = f.name
        """
    )


def downgrade() -> None:
    op.drop_constraint("story_feed_id_fkey", "story", schema="news", type_="foreignkey")
    op.drop_index("ix_story_feed_id", table_name="story", schema="news")
    op.drop_column("story", "feed_id", schema="news")
    op.drop_table("feed", schema="news")
