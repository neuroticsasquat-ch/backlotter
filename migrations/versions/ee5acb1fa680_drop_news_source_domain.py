"""drop news.source_domain (NEU-2686)

ADR-0032, spec AF-17 to AF-19: the source-quality gate is removed, and with it the table of
per-domain tiers and admin overrides it read. Feeds are now the only trust decision.

The drop ships in the same deploy as the code, a recorded exception to ADR-0031's
add-first-remove-later rule (spec D-2686.7): only a link run reads this table, and the merge is
made when no run is live. The seed migration `3a35e741e2ad` read the block overrides and is an
ancestor of this one, so they were carried into `news.feed.enabled` first on any database.

The downgrade recreates the table empty, under the same constraint names. The verdicts are
deleted, not archived (ADR-0032).

Revision ID: ee5acb1fa680
Revises: 3a35e741e2ad
Create Date: 2026-12-02 05:33:04.031945+00:00

"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "ee5acb1fa680"
down_revision = "3a35e741e2ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("source_domain", schema="news")


def downgrade() -> None:
    op.create_table(
        "source_domain",
        sa.Column("domain", sa.Text(), nullable=False),
        sa.Column("llm_tier", sa.Text(), nullable=True),
        sa.Column("llm_reason", sa.Text(), nullable=True),
        sa.Column("llm_model", sa.Text(), nullable=True),
        sa.Column("admin_override", sa.Text(), server_default=sa.text("'none'"), nullable=False),
        sa.Column(
            "first_seen_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("judged_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "llm_tier IS NULL OR llm_tier IN ('trusted', 'acceptable', 'low')",
            name="ck_source_domain_tier",
        ),
        sa.CheckConstraint(
            "admin_override IN ('none', 'block', 'allow', 'trust')",
            name="ck_source_domain_override",
        ),
        sa.PrimaryKeyConstraint("domain", name="source_domain_pkey"),
        schema="news",
    )
