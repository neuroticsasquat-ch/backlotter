"""**Film order** (NEU-3069): the one order a day's films come in, wherever the day is read.

Most popular first, by TMDB's popularity as stored now, the title breaking ties. The grouped
feed, the timeline's title rows and the digest's film rows and entries all sort by
`film_order_key`, so a film has one place in a day under every heading. What happened to the
film plays no part (D-1), and nor does how many outlets covered it (D-3).

Pure, so the backend's two callers cannot drift apart, and the frontend sorts nothing (D-4).
"""

import re

_LEADING_ARTICLE = re.compile(r"^(a|an|the)\s+", re.IGNORECASE)


def natural_title(title: str) -> str:
    """The natural sort key for a title or an organisation's name: leading "A", "An", "The"
    stripped, casefolded — the frontend's `naturalSortKey`."""
    return _LEADING_ARTICLE.sub("", title).casefold()


def film_order_key(
    popularity: float | None, title: str, tmdb_id: int
) -> tuple[bool, float, str, str, int]:
    """Popularity highest first, a film with none last (zero still ranks ahead of none), then
    the natural title, the title casefolded and `tmdb_id`, so two films equal on everything
    else still sort the same way twice."""
    return (
        popularity is None,
        -popularity if popularity is not None else 0.0,
        natural_title(title),
        title.casefold(),
        tmdb_id,
    )
