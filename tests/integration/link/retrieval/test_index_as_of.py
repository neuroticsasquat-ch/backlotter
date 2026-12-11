"""`build_candidate_index(as_of=...)` reconstructs the active set as it stood on a past date.

The eval harness scores a fixture whose stories are news from the weeks around its labeling
date. Films release continuously — 22% of the active catalog turns over in a month — so an
index built at wall-clock time is missing the very films the fixture's stories are about, and
those items score as recall failures of the path under test rather than as catalog drift.
Pinning the date makes the fixture a stable oracle instead of a decaying one.
"""

from datetime import UTC, date, datetime, timedelta

from upmovies.catalog.models import Film, FilmFieldChange
from upmovies.link.retrieval.index import build_candidate_index


async def test_as_of_keeps_a_film_that_has_since_released(session):
    """The case the harness actually hits: labeled while upcoming, released since."""
    film = Film(tmdb_id=1, title="Nagabandham", release_date=date(2026, 7, 28))
    session.add(film)
    await session.commit()

    # Wall clock: the film released, so it is out of scope and unreachable.
    today = await build_candidate_index(session, as_of=date(2026, 8, 8))
    assert today.size == 0
    assert today.films_for_token("nagabandham") == frozenset()

    # Pinned to when the story was news: in scope, exactly as it was then.
    pinned = await build_candidate_index(session, as_of=date(2026, 7, 1))
    assert pinned.size == 1
    assert pinned.films_for_token("nagabandham") == frozenset({film.id})


async def test_as_of_still_excludes_films_released_before_that_date(session):
    """Pinning rewinds the clock; it does not widen scope to released films."""
    session.add(Film(tmdb_id=2, title="Already Out", release_date=date(2026, 6, 1)))
    await session.commit()

    index = await build_candidate_index(session, as_of=date(2026, 7, 1))

    assert index.size == 0


async def test_as_of_does_not_override_excluded_status(session):
    """Status exclusion is not date-dependent — a canceled film stays out at any as_of."""
    session.add(
        Film(
            tmdb_id=3,
            title="Shelved Forever",
            release_date=date(2027, 1, 1),
            status="Canceled",
        )
    )
    await session.commit()

    index = await build_candidate_index(session, as_of=date(2026, 7, 1))

    assert index.size == 0


async def test_omitting_as_of_uses_wall_clock(session):
    """The production call site passes nothing and must keep its current behaviour."""
    session.add(
        Film(tmdb_id=4, title="Still Upcoming", release_date=date(date.today().year + 1, 7, 15))
    )
    session.add(Film(tmdb_id=5, title="Long Released", release_date=date(2000, 1, 1)))
    await session.commit()

    index = await build_candidate_index(session)

    assert index.size == 1


# --- history_at (NEU-2949) ------------------------------------------------------------------

# A link run's start on the replay day.
RUN = datetime(2026, 9, 10, 9, tzinfo=UTC)


def _change(film: Film, field: str, old: object, new: object, at: datetime) -> FilmFieldChange:
    return FilmFieldChange(
        film_id=film.id, field=field, old_value=old, new_value=new, changed_at=at
    )


async def test_history_keeps_a_film_whose_status_changed_since(session):
    """Released now, in post-production when the run read the catalog: only the rewind
    offers it."""
    film = Film(tmdb_id=6, title="Artificial", release_date=date(2026, 10, 2), status="Released")
    session.add(film)
    await session.flush()
    session.add(
        _change(film, "status", "Post Production", "Released", datetime(2026, 10, 2, tzinfo=UTC))
    )
    await session.commit()

    plain = await build_candidate_index(session, as_of=RUN.date())
    rewound = await build_candidate_index(session, history_at=RUN)

    assert plain.size == 0
    assert rewound.films_for_token("artificial") == frozenset({film.id})


async def test_history_reads_a_change_minutes_after_the_instant_as_not_yet_made(session):
    """TMDB marked it released minutes after the run had read the catalog: the run was
    offered it, so the replay must be too."""
    film = Film(tmdb_id=7, title="Closing Night", release_date=date(2026, 9, 12), status="Released")
    session.add(film)
    await session.flush()
    session.add(_change(film, "status", "Post Production", "Released", RUN + timedelta(minutes=12)))
    await session.commit()

    before = await build_candidate_index(session, history_at=RUN)
    after = await build_candidate_index(session, history_at=RUN + timedelta(minutes=13))

    assert before.films_for_token("closing") == frozenset({film.id})
    assert after.size == 0


async def test_history_still_excludes_a_status_reached_before_the_instant(session):
    """Canceled before the run: out of its set, rewound or not."""
    film = Film(tmdb_id=8, title="Shelved", release_date=date(2027, 1, 1), status="Canceled")
    session.add(film)
    await session.flush()
    session.add(_change(film, "status", "Planned", "Canceled", datetime(2026, 8, 1, tzinfo=UTC)))
    await session.commit()

    index = await build_candidate_index(session, history_at=RUN)

    assert index.size == 0


async def test_history_reads_the_release_date_of_that_instant(session):
    """Moved earlier since: dated before the replay day now, still to come on it."""
    film = Film(tmdb_id=9, title="Pulled Forward", release_date=date(2026, 9, 5))
    session.add(film)
    await session.flush()
    session.add(
        _change(film, "release_date", "2026-12-01", "2026-09-05", datetime(2026, 9, 15, tzinfo=UTC))
    )
    await session.commit()

    plain = await build_candidate_index(session, as_of=RUN.date())
    rewound = await build_candidate_index(session, history_at=RUN)

    assert plain.size == 0
    assert rewound.films_for_token("pulled") == frozenset({film.id})
