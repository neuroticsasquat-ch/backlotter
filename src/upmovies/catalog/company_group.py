"""Company groups: production companies treated as one when deciding whether a **company swap**
happened (CONTEXT.md **Company group**, NEU-3076 D-1).

TMDB often replaces one company name with another that is the same company or the same group
("Sky" to "Sky Cinema", Columbia Pictures to Sony Pictures). Those swaps publish nothing, and this
module is how the sweep tells them from a real change. Pure: no database, no clock.

Two companies are one group when either holds:

1. Both are in one entry of `KNOWN_GROUPS`, matched by TMDB company id.
2. Their names are equal once `FILLER_WORDS` are dropped (`company_name_key`).

TMDB's own parent-company field was the obvious source and was rejected: 4 of 527 companies asked
had one, Columbia's is empty, and it linked none of the 167 known swaps. The list changes a few
times a year at most, so it lives in code, where it gets review and a test, not in the database.

A group decides nothing else. A **follow** is still of one TMDB company, and a studio's page lists
only that company's films.
"""

import re
import unicodedata

FILLER_WORDS: frozenset[str] = frozenset(
    """
    a and cinema co companies company content corp corporation entertainment entertainments film
    films gmbh group inc independent international limited llc ltd media motion movie movies of
    picture pictures production productions pvt studio studios the
    """.split()
)
"""Words dropped before two names are compared. "cinema" is one of them, so "Sky" and "Sky
Cinema" are one company, which is the ticket's own example."""

KNOWN_GROUPS: tuple[tuple[str, frozenset[int]], ...] = (
    ("Sony", frozenset({34, 82346, 5, 559, 3287, 58, 2251, 11341})),
    (
        "Disney",
        frozenset({2, 6125, 158526, 3, 420, 1, 127928, 25, 141821, 127929, 43}),
    ),
    ("Universal", frozenset({33, 10146, 6704, 521})),
    (
        "Amazon MGM",
        frozenset({210099, 20580, 208240, 21, 41, 267168, 60, 242583, 242584}),
    ),
    (
        "Paramount",
        frozenset({4, 24955, 96540, 304345, 82819, 115416, 179999, 173807, 316741}),
    ),
    ("Warner Bros.", frozenset({174, 17, 257419, 12, 184898})),
    ("Blumhouse", frozenset({3172, 76907, 314016})),
    ("Lionsgate", frozenset({1632, 216653, 8147})),
    ("Artists Equity", frozenset({187968, 315089})),
    ("STX", frozenset({47729, 270158})),
    ("Globo", frozenset({205328, 46430})),
    ("UFA", frozenset({24307, 314619})),
    ("Onassis", frozenset({132155, 187189})),
    ("ICA", frozenset({296849, 16418})),
    ("Latvian Academy of Culture", frozenset({100382, 127616})),
    ("Filmiki", frozenset({150829, 64210})),
)
"""The known groups, by TMDB company id (NEU-3076, "Known groups"). Each name is a label for the
reader of this file and is never shown.

The observed swaps put most of these here. The majors beyond them were a product choice, at an
accepted cost: a film moving from Searchlight to 20th Century publishes nothing. An id in two
groups would make grouping depend on order, and a unit test refuses it."""

_GROUP_OF: dict[int, str] = {
    company_id: name for name, company_ids in KNOWN_GROUPS for company_id in company_ids
}

_WORD = re.compile(r"\w+")

Company = tuple[int, str]
"""A company as grouping reads it: `(tmdb_id, name)`."""


def company_name_key(name: str) -> tuple[str, ...]:
    """The words two company names are compared on: accents stripped (NFKD), casefolded, split
    on word characters, and `FILLER_WORDS` dropped, in order.

    A name made only of filler words keeps all of them, so "Film Company" and "The Film
    Company" stay two names rather than both reducing to nothing and matching everything
    else that does."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    words = tuple(_WORD.findall(stripped.casefold()))
    kept = tuple(word for word in words if word not in FILLER_WORDS)
    return kept or words


def same_company_group(a: Company, b: Company) -> bool:
    """Whether two `(tmdb_id, name)` companies are one **company group** (D-1)."""
    a_id, a_name = a
    b_id, b_name = b
    if a_id == b_id:
        return True
    a_group = _GROUP_OF.get(a_id)
    if a_group is not None and a_group == _GROUP_OF.get(b_id):
        return True
    return company_name_key(a_name) == company_name_key(b_name)


def cancel_same_group(
    arrived: list[Company], left: list[Company]
) -> tuple[list[Company], list[Company]]:
    """What is left of one observation once same-group changes cancel out (D-2). Returns
    `(arrived, left)`, each in its given order.

    Not one for one. A company is dropped when **any** company on the other side is its group,
    so Atomic Monster and Blumhouse Productions leaving as Blumhouse Atomic joins leaves
    nothing on either side."""
    kept_arrived = [a for a in arrived if not any(same_company_group(a, b) for b in left)]
    kept_left = [b for b in left if not any(same_company_group(a, b) for a in arrived)]
    return kept_arrived, kept_left
