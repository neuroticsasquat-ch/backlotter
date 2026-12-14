"""add news.story.news_score and link_basis, widen the decider check, add
ingest.run_classifier_health (NEU-3047)

Spec D-3047.8, D-3047.9, D-3047.12: the news-value classifier's score on every story the
inference service scored; what the link call judged when it linked a story (`identity` or
`identity+news`); a third decider, `classifier`, on `ck_story_link_decided_by`; and one
classifier health row per link run under `LINK_ARRANGEMENT=identity>cluster-news`. The check
constraints are named to match the models.

Expand-only: two nullable columns, a new table nothing reads yet, a decider check widened to
admit a value the outgoing container never writes and a basis check a NULL satisfies. The
outgoing container reads and writes stories unchanged. No backfill: a story linked before this
ships keeps `link_basis` NULL, which reads as `identity+news`. The downgrade narrows the decider
check back, so it fails while a classifier rejection is stored: reset those stories first.

Revision ID: 9f592dc703f6
Revises: 06b38c3d82c0
Create Date: 2026-12-14 22:02:52.665703+00:00

"""

import sqlalchemy as sa
from alembic import op


revision = "9f592dc703f6"
down_revision = "06b38c3d82c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "run_classifier_health",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("stories_scored", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "classifier_rejections", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "candidates_retrieved", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("candidates_offered", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("soft_breach", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("news_model_sha256", sa.Text(), nullable=True),
        sa.Column("ranker_model_sha256", sa.Text(), nullable=True),
        sa.Column("tagger_model_sha256", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "candidates_retrieved >= 0 AND candidates_offered >= 0 "
            "AND candidates_offered <= candidates_retrieved",
            name="ck_run_classifier_health_candidates",
        ),
        sa.CheckConstraint(
            "stories_scored >= 0 AND classifier_rejections >= 0 "
            "AND classifier_rejections <= stories_scored",
            name="ck_run_classifier_health_counts",
        ),
        sa.ForeignKeyConstraint(["run_id"], ["ingest.ingest_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_run_classifier_health_run"),
        schema="ingest",
    )
    op.add_column("story", sa.Column("news_score", sa.Float(), nullable=True), schema="news")
    op.add_column("story", sa.Column("link_basis", sa.Text(), nullable=True), schema="news")
    op.create_check_constraint(
        "ck_story_link_basis",
        "story",
        "link_basis IN ('identity', 'identity+news')",
        schema="news",
    )
    op.drop_constraint("ck_story_link_decided_by", "story", schema="news", type_="check")
    op.create_check_constraint(
        "ck_story_link_decided_by",
        "story",
        "link_decided_by IN ('rule', 'model', 'classifier')",
        schema="news",
    )


def downgrade() -> None:
    op.drop_constraint("ck_story_link_decided_by", "story", schema="news", type_="check")
    op.create_check_constraint(
        "ck_story_link_decided_by",
        "story",
        "link_decided_by IN ('rule', 'model')",
        schema="news",
    )
    op.drop_constraint("ck_story_link_basis", "story", schema="news", type_="check")
    op.drop_column("story", "link_basis", schema="news")
    op.drop_column("story", "news_score", schema="news")
    op.drop_table("run_classifier_health", schema="ingest")
