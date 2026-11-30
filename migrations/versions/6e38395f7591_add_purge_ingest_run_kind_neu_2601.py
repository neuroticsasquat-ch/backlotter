"""add purge ingest run kind (NEU-2601)

AM-22, ADR-0030: `python -m upmovies.pipeline_run purge` opens runs of its own kind, so the
constraint has to admit it before the first purge slot writes a row.

Revision ID: 6e38395f7591
Revises: 3016b0d81209
Create Date: 2026-11-30 03:00:00.000000+00:00

"""

from alembic import op

revision = "6e38395f7591"
down_revision = "3016b0d81209"
branch_labels = None
depends_on = None

# By hand: autogenerate does not diff a CHECK constraint on a table that already exists
# (AGENTS.md).
_NEW = "'tmdb', 'feeds', 'link', 'synthesize', 'sweep', 'providers', 'notify', 'digest', 'purge'"
_OLD = "'tmdb', 'feeds', 'link', 'synthesize', 'sweep', 'providers', 'notify', 'digest'"


def upgrade() -> None:
    op.execute("ALTER TABLE ingest.ingest_run DROP CONSTRAINT ck_ingest_run_kind")
    op.execute(
        f"ALTER TABLE ingest.ingest_run ADD CONSTRAINT ck_ingest_run_kind CHECK (kind IN ({_NEW}))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM ingest.ingest_run WHERE kind = 'purge'")
    op.execute("ALTER TABLE ingest.ingest_run DROP CONSTRAINT ck_ingest_run_kind")
    op.execute(
        f"ALTER TABLE ingest.ingest_run ADD CONSTRAINT ck_ingest_run_kind CHECK (kind IN ({_OLD}))"
    )
