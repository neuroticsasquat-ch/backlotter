"""A film's **opening**: the day it first reaches theaters for this site's readers (NEU-3064).

One date and one country:

1. the earliest **US** theatrical date, limited or wide;
2. failing that, the earliest theatrical date in any of the film's **origin countries**;
3. failing that, none.

Premieres, digital, disc and TV never count, and neither does a date in a country that is neither
the US nor an origin country. The primary release date is never used: it is the earliest release
of any type anywhere, which is routinely a premiere (`release_grade`).

The opening is what turns a film's stage to Released (`public.arc.derive_arc_stage`): not before
it, and always from that day on. Unlike the **headline release** (`catalog.headline_release`) it
is always the *first* date, never the next one, so a film that opened limited last week and goes
wide next week has opened.

**The day is the US Eastern calendar day** (`opening_today`), for the stage and the film page's
opens line only. Release dates are stored at midnight UTC and read as their UTC calendar date, as
`headline_releases` reads them; only "today" moves to Eastern.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Date, and_, any_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import Film, FilmReleaseDate
from upmovies.catalog.release_grade import PRIMARY_REGION, THEATRICAL_RELEASE_TYPES

_OPENING_ZONE = ZoneInfo("America/New_York")
"""The one clock a film's opening day is judged by. Named here and nowhere else."""


@dataclass(frozen=True, slots=True)
class Opening:
    """One film's opening: the UTC calendar date of its first qualifying theatrical row, and
    that row's country (`US` or one of the film's origin countries)."""

    date: date
    country: str


def opening_today(now: datetime | None = None) -> date:
    """Today as US Eastern reckons it: the day a film's opening is judged against.

    `now` is for tests; production callers pass nothing and get the wall clock.
    """
    return (now or datetime.now(UTC)).astimezone(_OPENING_ZONE).date()


async def openings(session: AsyncSession, film_ids: Collection[UUID]) -> dict[UUID, Opening]:
    """The opening of each of `film_ids` that has one, in one statement for the whole batch.

    Films with no opening are **absent**; a caller treats the absence as "TMDB's status
    decides". US rows sort before origin rows, then the earliest date, then row id, so the first
    row per film under `DISTINCT ON` *is* the rule.
    """
    if not film_ids:
        return {}

    is_us = FilmReleaseDate.iso_3166_1 == PRIMARY_REGION
    opening_date = cast(func.timezone("UTC", FilmReleaseDate.release_date), Date)
    rows = await session.execute(
        select(
            FilmReleaseDate.film_id,
            opening_date.label("opening_date"),
            FilmReleaseDate.iso_3166_1,
        )
        .join(Film, Film.id == FilmReleaseDate.film_id)
        .where(
            FilmReleaseDate.film_id.in_(list(film_ids)),
            FilmReleaseDate.release_type.in_(tuple(sorted(THEATRICAL_RELEASE_TYPES))),
            or_(
                is_us,
                # An empty origin code is no country, as `displayable_regions` and
                # `headline_releases` both treat it.
                and_(
                    FilmReleaseDate.iso_3166_1 != "",
                    FilmReleaseDate.iso_3166_1 == any_(Film.origin_country),
                ),
            ),
        )
        .distinct(FilmReleaseDate.film_id)
        .order_by(
            FilmReleaseDate.film_id.asc(),
            is_us.desc(),
            opening_date.asc(),
            FilmReleaseDate.id.asc(),
        )
    )
    return {row.film_id: Opening(date=row.opening_date, country=row.iso_3166_1) for row in rows}
