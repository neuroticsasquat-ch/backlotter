"""When a TMDB credit was created, read from its id (NEU-3078, D-3078.6).

A TMDB `credit_id` is a 24-digit hex id whose first eight digits are its creation time in Unix
seconds. That is the one record of when somebody joined a film's cast that survives the
delete-and-rebuild of `catalog.film_credit`, and it is what tells a **billing move** from a
casting: somebody who rises into the top five billed was in the cast all along when their
credit is older than the film's first observation.

Lives in `catalog` because two callers ask it and must agree: the sweep, deciding whether a
rise is news (`ingest.sweep.credit_events`), and `scripts/prune_billing_move_cards.py`,
correcting the updates published before that rule.
"""

import re
from collections.abc import Collection, Iterable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import FilmCredit

_CREDIT_ID = re.compile(r"[0-9a-f]{24}", re.IGNORECASE)


def credit_created_at(credit_id: str) -> datetime | None:
    """The creation time a TMDB credit id carries, or None for an id of another form.

    None is "unknown", and every caller reads unknown as new, which is the behaviour before
    this existed. TMDB sometimes reissues an id; the credit then reads as new too.
    """
    if not _CREDIT_ID.fullmatch(credit_id):
        return None
    return datetime.fromtimestamp(int(credit_id[:8], 16), tz=UTC)


def joined_at(credit_ids: Iterable[str]) -> datetime | None:
    """When a person joined a film's cast: the oldest of their cast credits' creation times,
    or None when none of the ids can be read."""
    times = [t for t in map(credit_created_at, credit_ids) if t is not None]
    return min(times, default=None)


async def cast_joined_at(
    session: AsyncSession, *, film_id: UUID, person_ids: Collection[int]
) -> dict[int, datetime | None]:
    """For each person, when they joined the film's cast as `catalog.film_credit` holds it now,
    at any billing. A person with no cast credit on the film is absent from the result."""
    if not person_ids:
        return {}
    rows = await session.execute(
        select(FilmCredit.person_id, FilmCredit.credit_id).where(
            FilmCredit.film_id == film_id,
            FilmCredit.credit_type == "cast",
            FilmCredit.person_id.in_(person_ids),
        )
    )
    ids: dict[int, list[str]] = {}
    for person_id, credit_id in rows:
        ids.setdefault(person_id, []).append(credit_id)
    return {person_id: joined_at(credit_ids) for person_id, credit_ids in ids.items()}
