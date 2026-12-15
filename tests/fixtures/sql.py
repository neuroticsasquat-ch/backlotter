"""Counting the SQL a request runs, for the tests that pin a lookup as batched."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event

from upmovies.db import engine as app_engine


@contextmanager
def count_statements(*fragments: str) -> Iterator[dict[str, int]]:
    """Count the statements the app runs that mention each of `fragments`, a table name as a
    rule: `with count_statements("film_credit") as counts`, then read `counts` after the block.

    It listens on the app's own engine, not the `session` fixture's, because a request made
    through `client` runs there. A fragment is matched against the lowercased statement, so one
    statement that mentions two fragments counts once under each.
    """
    counts = dict.fromkeys(fragments, 0)

    def _count(conn, cursor, statement, parameters, context, executemany):
        sql = statement.lower()
        for fragment in fragments:
            if fragment in sql:
                counts[fragment] += 1

    event.listen(app_engine.sync_engine, "before_cursor_execute", _count)
    try:
        yield counts
    finally:
        event.remove(app_engine.sync_engine, "before_cursor_execute", _count)
