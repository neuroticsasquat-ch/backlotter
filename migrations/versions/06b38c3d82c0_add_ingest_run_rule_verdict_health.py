"""add ingest.run_rule_verdict_health (NEU-2953)

Rule-verdicts spec §4.9: one row per link run whose `LINK_RULE_REJECT_MODE` is not `off`,
counting the stories the rule decided and, where the model decided them too, how often the
two agreed. The check constraints are named to match the model.

Expand-only: a new table nothing reads yet, so the outgoing container runs unchanged. The
downgrade drops it and what it recorded.

Revision ID: 06b38c3d82c0
Revises: 3e7b9c1d4a52
Create Date: 2026-12-11 17:29:18.925028+00:00

"""

import sqlalchemy as sa
from alembic import op


revision = "06b38c3d82c0"
down_revision = "3e7b9c1d4a52"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "run_rule_verdict_health",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("stories_seen", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rule_links", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rule_rejections", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("undecided", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reject_agree", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reject_disagree", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("link_agree", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("link_disagree", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("audited", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("audit_agree", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "audit_agree >= 0 AND audit_agree <= audited AND audited <= rule_rejections",
            name="ck_run_rule_verdict_health_audit",
        ),
        sa.CheckConstraint(
            "link_agree >= 0 AND link_disagree >= 0 AND link_agree + link_disagree <= rule_links",
            name="ck_run_rule_verdict_health_link_side",
        ),
        sa.CheckConstraint(
            "reject_agree >= 0 AND reject_disagree >= 0 "
            "AND reject_agree + reject_disagree <= rule_rejections",
            name="ck_run_rule_verdict_health_reject_side",
        ),
        sa.CheckConstraint(
            "rule_links >= 0 AND rule_rejections >= 0 AND undecided >= 0 "
            "AND rule_links + rule_rejections + undecided = stories_seen",
            name="ck_run_rule_verdict_health_outcomes",
        ),
        sa.CheckConstraint("stories_seen >= 0", name="ck_run_rule_verdict_health_denominator"),
        sa.ForeignKeyConstraint(["run_id"], ["ingest.ingest_run.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_run_rule_verdict_health_run"),
        schema="ingest",
    )


def downgrade() -> None:
    op.drop_table("run_rule_verdict_health", schema="ingest")
