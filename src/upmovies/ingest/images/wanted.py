"""What the catalog names: every image file the image host may be asked for (NEU-3106, spec
§3, §6.3 step 1).

Four tables carry an image path, and each is rendered at its own sizes. A path is expanded to
one key per size, `{size}/{file}`, the shape the image host serves and stores under. Watch
provider logos are in the catalog and no page renders them, so they are not wanted (spec §2).
"""

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from upmovies.catalog.models import Collection, Film, Person, ProductionCompany

# The image host's own rule for a file (`frontend/src/lib/image-host.ts`): anything else it
# answers 404 for, so storing it would be storing what nobody can ask for.
_FILE = re.compile(r"/(?P<file>[A-Za-z0-9_-]+\.(?:jpg|png))")

# Which column feeds which sizes (spec §3). `w154` is the digest's, and `w780` the film page's
# `og:image`.
_SOURCES: tuple[tuple[InstrumentedAttribute[str | None], tuple[str, ...]], ...] = (
    (Film.poster_path, ("w92", "w154", "w185", "w342", "w780")),
    (Person.profile_path, ("w92", "w185")),
    (ProductionCompany.logo_path, ("w92", "w185")),
    (Collection.poster_path, ("w92", "w185", "w342")),
)


@dataclass
class WantedImages:
    """The files the catalog names, and the paths that name none."""

    keys: set[str] = field(default_factory=set)
    """`{size}/{file}`, each once however many rows share the path."""

    skipped: int = 0
    """Distinct paths that are not a `.jpg` or `.png` the image host would serve. Counted, not
    fetched."""


async def read_wanted(session: AsyncSession) -> WantedImages:
    """Every distinct image path in the four tables, expanded to its sizes."""
    wanted = WantedImages()
    skipped: set[str] = set()
    for column, sizes in _SOURCES:
        # DISTINCT returns one NULL for every row without an image; it names no file.
        paths = (await session.execute(select(column).distinct())).scalars()
        for path in paths:
            if path is None:
                continue
            match = _FILE.fullmatch(path)
            if match is None:
                skipped.add(path)
                continue
            wanted.keys.update(f"{size}/{match['file']}" for size in sizes)
    wanted.skipped = len(skipped)
    return wanted
