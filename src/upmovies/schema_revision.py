"""Whether the database's schema revision is the one this image was built against (NEU-2656).

The API migrates at start (`alembic upgrade head` in the `prod` command), and once jobs run in
a worker of their own the two deploy separately: the worker's deploy can be refused by its gate
while the API's goes through. A job would then run old code against a newer schema, and nothing
would say so until a job broke. So every scheduled job compares the two before it does anything
(`pipeline_run._run_mode`) and refuses on any difference, in either direction — strict, as
tvbf's check is (spec `bl-prefect-adoption-project-spec.md` §4.3, D13, ADR-0031 decision 7).

A database with no `app.alembic_version` passes: the test database is built with `create_all`
and has none. The deploy gate does not run this check.
"""

from functools import cache
from pathlib import Path
from typing import NamedTuple

from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
"""The image's own migrations: `/app/migrations` beside `/app/src` (`PYTHONPATH`).

The directory the API's `alembic upgrade head` reads at start, so the head computed from it is
the revision this image's code was written against."""


class RevisionMismatch(NamedTuple):
    """The head revision(s) the image carries and the revision(s) the database is at."""

    image: frozenset[str]
    database: frozenset[str]

    def __str__(self) -> str:
        image = ", ".join(sorted(self.image))
        database = ", ".join(sorted(self.database)) or "none"
        return f"image {image}, database {database}"


@cache
def image_heads() -> frozenset[str]:
    """The head revision(s) this image carries: one, which CI's single-head check holds.

    Raises, naming the path, when `migrations/` is not where this file's path says, so a job
    crashes with that message rather than refusing over a mismatch it never measured.
    """
    if not MIGRATIONS_DIR.is_dir():
        raise RuntimeError(f"no migrations directory at {MIGRATIONS_DIR}")
    return frozenset(ScriptDirectory(str(MIGRATIONS_DIR)).get_heads())


async def database_revisions(database_url: SecretStr) -> frozenset[str] | None:
    """The revision(s) in `app.alembic_version`, or None when that table does not exist.

    On an engine of its own, without a pool, and disposed before returning: the check runs in
    an event loop of its own ahead of the job's, and a pooled asyncpg connection cannot cross
    from one loop to the next.
    """
    engine = create_async_engine(database_url.get_secret_value(), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            exists = await conn.scalar(text("SELECT to_regclass('app.alembic_version')"))
            if exists is None:
                return None
            rows = await conn.scalars(text("SELECT version_num FROM app.alembic_version"))
            return frozenset(rows)
    finally:
        await engine.dispose()


async def find_mismatch(database_url: SecretStr) -> RevisionMismatch | None:
    """None when the database is at this image's head or has no `app.alembic_version`;
    otherwise what each side says."""
    database = await database_revisions(database_url)
    if database is None:
        return None
    image = image_heads()
    if database == image:
        return None
    return RevisionMismatch(image=image, database=database)
