"""`catalog.opening.openings` (NEU-3064, D-1): which single date and country is a film's opening.

Each case fixes a film's release rows relative to `DAY` and pins the opening, or its absence.
The rule: the earliest US theatrical date, limited or wide; failing that, the earliest
theatrical date in any origin country; failing that, none.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from tests.fixtures.catalog import add_film
from upmovies.catalog.models import FilmReleaseDate
from upmovies.catalog.opening import Opening, openings

DAY = date(2026, 12, 16)


def _at(days: int) -> datetime:
    return datetime.combine(DAY + timedelta(days=days), datetime.min.time(), tzinfo=UTC)


CASES = [
    pytest.param(["US"], [("US", 3, 20), ("US", 2, 10)], (10, "US"), id="limited-before-wide"),
    pytest.param(
        ["FR"],
        [("FR", 3, -40), ("US", 3, 20)],
        (20, "US"),
        id="us-beats-an-earlier-own-country-date",
    ),
    pytest.param(["FR"], [("FR", 2, 5), ("FR", 3, 9)], (5, "FR"), id="own-country-fallback"),
    pytest.param(
        ["DE", "AT"], [("AT", 3, 7), ("DE", 3, 12)], (7, "AT"), id="any-of-several-origin-countries"
    ),
    pytest.param(
        ["US"],
        [("US", 1, -30), ("US", 4, -20), ("US", 6, -10), ("US", 5, -5), ("US", 3, 14)],
        (14, "US"),
        id="premiere-digital-disc-and-tv-never-count",
    ),
    pytest.param(
        ["FR"], [("DE", 3, -30), ("FR", 3, 3)], (3, "FR"), id="a-third-country-never-counts"
    ),
    pytest.param(["FR"], [("DE", 3, -30), ("US", 1, -60)], None, id="none"),
    pytest.param(None, [("FR", 3, 2)], None, id="no-origin-and-no-us-date"),
    pytest.param([""], [("", 3, 2)], None, id="an-empty-origin-code-is-no-country"),
]


@pytest.mark.parametrize(("origin", "rows", "expected"), CASES)
async def test_opening(session, origin, rows, expected):
    film = await add_film(session, tmdb_id=1, origin_country=origin, release_date=DAY)
    for iso_3166_1, release_type, offset in rows:
        session.add(
            FilmReleaseDate(
                film_id=film.id,
                iso_3166_1=iso_3166_1,
                release_type=release_type,
                release_date=_at(offset),
            )
        )
    await session.flush()

    result = await openings(session, [film.id])

    if expected is None:
        assert result == {}
    else:
        days, country = expected
        assert result == {film.id: Opening(date=DAY + timedelta(days=days), country=country)}


async def test_one_statement_answers_a_batch(session):
    """Films with no opening are absent, the rest keyed by id."""
    first = await add_film(session, tmdb_id=1, origin_country=["US"])
    second = await add_film(session, tmdb_id=2, origin_country=["JP"])
    none = await add_film(session, tmdb_id=3, origin_country=["US"])
    session.add_all(
        [
            FilmReleaseDate(film_id=first.id, iso_3166_1="US", release_type=3, release_date=_at(1)),
            FilmReleaseDate(
                film_id=second.id, iso_3166_1="JP", release_type=2, release_date=_at(-3)
            ),
        ]
    )
    await session.flush()

    assert await openings(session, [first.id, second.id, none.id]) == {
        first.id: Opening(date=DAY + timedelta(days=1), country="US"),
        second.id: Opening(date=DAY - timedelta(days=3), country="JP"),
    }


async def test_no_films_is_no_query(session):
    assert await openings(session, []) == {}
