"""One link and synthesize run at a time (NEU-3057, ADR-0036).

The hourly and the daily job both run `link` then `synthesize`. Two link runs at once would
select the same pending stories and judge each twice, and two cluster calls on one film
could each create its event; two synthesize runs would each summarize the same event. So the
two stages run under one Postgres advisory lock, held on a connection of its own from before
`link` starts until `synthesize` ends:

- **The daily job waits for it.** Its run carries the recheck and the day's TMDB changes, so it
  must not be skipped; an hourly job holds the lock for a few minutes at most.
- **The hourly job does not.** When the lock is taken it skips both stages and succeeds: the
  run holding it is linking the same stories.

The connection is closed rather than returned to the pool when the stages end, however they
end, so the server releases the lock with it and no pooled connection can carry it into a
later checkout. A process that dies holding it loses the connection, and the lock, with it.

`POST /admin/ingest/link` and `/synthesize` do not take the lock: a run started by hand is
started by someone who can see what else is running (`/admin/runs`).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import func, select

from upmovies.db import engine

# The lock's key: any bigint no other advisory lock in this database uses. None does.
LINK_LOCK_KEY = 3_057_000_001


@asynccontextmanager
async def link_lock(*, wait: bool) -> AsyncIterator[bool]:
    """Hold the link-and-synthesize lock for the body. With `wait`, block until it is free and
    yield True; without, yield whether it was free, and hold it only if it was."""
    async with engine.connect() as conn:
        try:
            if wait:
                await conn.execute(select(func.pg_advisory_lock(LINK_LOCK_KEY)))
                held = True
            else:
                held = bool(
                    (
                        await conn.execute(select(func.pg_try_advisory_lock(LINK_LOCK_KEY)))
                    ).scalar_one()
                )
            await conn.commit()
            yield held
        finally:
            # Closes the connection, which releases a session-level lock server-side.
            await conn.invalidate()
