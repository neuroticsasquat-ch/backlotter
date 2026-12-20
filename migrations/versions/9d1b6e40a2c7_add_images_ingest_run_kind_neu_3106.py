"""add images ingest run kind (NEU-3106)

IM-1, ADR-0036: `python -m upmovies.pipeline_run images` opens runs of its own kind, so the
constraint has to admit it before the first images slot writes a row.

Revision ID: 9d1b6e40a2c7
Revises: c7e2a4f19d63
Create Date: 2026-12-20 18:00:00.000000+00:00

"""

from alembic import op

revision = "9d1b6e40a2c7"
down_revision = "c7e2a4f19d63"
branch_labels = None
depends_on = None

# By hand: autogenerate does not diff a CHECK constraint on a table that already exists
# (AGENTS.md).
_NEW = (
    "'tmdb', 'feeds', 'link', 'synthesize', 'sweep', 'providers', 'notify', 'digest', 'purge', "
    "'images'"
)
_OLD = "'tmdb', 'feeds', 'link', 'synthesize', 'sweep', 'providers', 'notify', 'digest', 'purge'"


def upgrade() -> None:
    op.execute("ALTER TABLE ingest.ingest_run DROP CONSTRAINT ck_ingest_run_kind")
    op.execute(
        f"ALTER TABLE ingest.ingest_run ADD CONSTRAINT ck_ingest_run_kind CHECK (kind IN ({_NEW}))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM ingest.ingest_run WHERE kind = 'images'")
    op.execute("ALTER TABLE ingest.ingest_run DROP CONSTRAINT ck_ingest_run_kind")
    op.execute(
        f"ALTER TABLE ingest.ingest_run ADD CONSTRAINT ck_ingest_run_kind CHECK (kind IN ({_OLD}))"
    )
