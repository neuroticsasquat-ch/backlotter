"""`app.alembic_version` for the schema check's tests (NEU-2656).

The suite's database is built with `create_all`, so it has no `app.alembic_version` and every
job's schema check passes. `stamp_revision` creates the table holding one revision for a test
and drops it afterwards. It is not in `DatabaseInventory`, which is read before any test runs,
so the per-test reset never sees it; the drop is the only cleanup it gets.

Both helpers run on a pool-less engine in an event loop of their own, so a synchronous test that
drives `pipeline_run.main` (which runs loops of its own) and an async test can both call them.
"""

import asyncio
import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


def run_sql(sql: str, **params: Any) -> Any:
    """Run one statement against the suite's database and commit. Returns the first column of
    the first row, when the statement returns rows."""

    async def go() -> Any:
        engine = create_async_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(sql), params)
                return result.scalar() if result.returns_rows else None
        finally:
            await engine.dispose()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(go())
    # Called from an async test: `asyncio.run` refuses inside a running loop, so on a thread.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, go()).result()


@pytest.fixture
def stamp_revision(test_engine) -> Iterator[Callable[[str], None]]:
    """Call with a revision to make it the one `app.alembic_version` holds.

    Takes `test_engine` for the schemas it builds: a synchronous test asks for no other
    database fixture, and run alone it would find no `app` schema to put the table in."""

    def stamp(revision: str) -> None:
        run_sql(
            "CREATE TABLE IF NOT EXISTS app.alembic_version "
            "(version_num varchar(32) NOT NULL PRIMARY KEY)"
        )
        run_sql("DELETE FROM app.alembic_version")
        run_sql("INSERT INTO app.alembic_version (version_num) VALUES (:v)", v=revision)

    yield stamp
    run_sql("DROP TABLE IF EXISTS app.alembic_version")
