"""The rows the pre-model steps read (NEU-3047, spec D-3047.2).

One builder for one contract: the link stage's request to the inference service and
`scripts/spike_export.py`'s rows are both made here, so what production sends the trained
models and what they were trained and frozen on cannot drift apart. A row is a story's
headline and dek and its candidates as retrieval offered them, each candidate with the catalog
fields the ranker reads and its **seed-grade credits** (director, writers, top-5 billed cast),
its production companies and collection, as `ml/`'s `CreditBook` reads them.

Production sends the credits as they stand at the run. A replay (`replay_arrangement.py`) and
the spike's export send them rewound to the day judged, through `credits_at`: only seed-grade
credits and companies have a change history, which is why only they are sent at all (D-3039.1).
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import (
    Film,
    FilmCompanyChange,
    FilmCredit,
    FilmCreditChange,
    FilmProductionCompany,
    Person,
    ProductionCompany,
)
from upmovies.catalog.queries import seed_grade_credit_clause
from upmovies.link.retrieval.select import CandidateSet

# The overview the rows carry: the first 300 characters, as the spike exported it.
_OVERVIEW_MAX = 300


@dataclass(frozen=True)
class Credit:
    """One credit of a film. `job` is None for a cast credit; `order` is its billing. A
    production company is a credit of `kind="company"` with the company's id as `person_id`."""

    film_id: UUID
    person_id: int
    name: str
    kind: str
    job: str | None = None
    character: str | None = None
    order: int | None = None

    @property
    def key(self) -> tuple[UUID, int, str, str | None]:
        return (self.film_id, self.person_id, self.kind, None if self.kind == "cast" else self.job)


@dataclass(frozen=True)
class CreditChange:
    """A `film_credit_change` (or `film_company_change`) row: `change` is `added` or
    `removed`. A company change carries the company as `person_id` and `kind="company"`."""

    film_id: UUID
    person_id: int
    name: str
    kind: str
    job: str | None
    change: str
    changed_at: datetime

    @property
    def key(self) -> tuple[UUID, int, str, str | None]:
        return (self.film_id, self.person_id, self.kind, None if self.kind == "cast" else self.job)


def credits_at(
    credits: Iterable[Credit], changes: Iterable[CreditChange], cut: datetime
) -> list[Credit]:
    """The credits as they stood at `cut`, read back from today's through the change history.

    A credit's state at the cut is the one before its first change at or after it: a first
    change `added` means it was absent then, `removed` that it was present. A credit with no
    change since stands as it is today. A credit restored this way comes back with no
    character and at the end of the billing order, since a removal row records neither."""
    first: dict[tuple[UUID, int, str, str | None], CreditChange] = {}
    for ch in sorted(changes, key=lambda c: c.changed_at):
        if ch.changed_at >= cut:
            first.setdefault(ch.key, ch)
    now = list(credits)
    current = {c.key for c in now}
    kept = [c for c in now if not (c.key in first and first[c.key].change == "added")]
    restored = [
        Credit(film_id=ch.film_id, person_id=ch.person_id, name=ch.name, kind=ch.kind, job=ch.job)
        for k, ch in first.items()
        if ch.change == "removed" and k not in current
    ]
    return kept + sorted(restored, key=lambda c: (str(c.film_id), c.name))


def billed(credits: Iterable[Credit]) -> list[Credit]:
    """Cast in billing order, as the index orders it: by order with no order last, then name."""
    cast = [c for c in credits if c.kind == "cast"]
    return sorted(cast, key=lambda c: (c.order is None, c.order or 0, c.name))


def credit_state(credits: Sequence[Credit]) -> dict[str, Any]:
    """A film's credits as `ml/` reads them: cast in billing order with character, the crew by
    job, the companies by name."""
    crew = sorted(
        (c for c in credits if c.kind == "crew"), key=lambda c: (c.job or "", c.order or 0, c.name)
    )
    return {
        "cast": [
            {"name": c.name, "character": c.character, "order": c.order} for c in billed(credits)
        ],
        "crew": [{"name": c.name, "job": c.job} for c in crew],
        "companies": sorted({c.name for c in credits if c.kind == "company"}),
    }


def candidate_rows(
    candidates: CandidateSet,
    tmdb_by_film: Mapping[UUID, int | None],
    credits_by_film: Mapping[UUID, Sequence[Credit]] | None = None,
) -> list[dict[str, Any]]:
    """The offered candidates, best first, each with its 1-based `n` as the prompt numbers it.
    With `credits_by_film`, each carries its credit state under `credits`; a film with no
    credit reads as an empty state, never as a missing one, as the spike's side file listed
    every film of the day's index."""
    rows = []
    for n, c in enumerate(candidates.candidates, start=1):
        row: dict[str, Any] = {
            "n": n,
            "film_id": str(c.film.film_id),
            "tmdb_id": tmdb_by_film.get(c.film.film_id),
            "title": c.film.title,
            "original_title": c.film.original_title,
            "titles": [t.text for t in c.film.titles],
            "year": c.film.year,
            "director": c.film.director,
            "cast": list(c.film.cast),
            "collection": c.film.collection,
            "genres": list(c.film.genres),
            "overview": (c.film.overview or "")[:_OVERVIEW_MAX],
            "score": round(c.score, 4),
        }
        if credits_by_film is not None:
            row["credits"] = {
                **credit_state(credits_by_film.get(c.film.film_id, ())),
                "collection": c.film.collection,
            }
        rows.append(row)
    return rows


def story_row(
    *,
    story_id: str,
    title: str,
    dek: str,
    candidates: CandidateSet,
    tmdb_by_film: Mapping[UUID, int | None],
    credits_by_film: Mapping[UUID, Sequence[Credit]],
) -> dict[str, Any]:
    """One story as `/score` takes it."""
    return {
        "id": story_id,
        "title": title,
        "dek": dek,
        "candidates": candidate_rows(candidates, tmdb_by_film, credits_by_film),
    }


async def load_seed_credits(
    session: AsyncSession, film_ids: Iterable[UUID] | None = None
) -> dict[UUID, list[Credit]]:
    """The films' seed-grade credits and production companies as they stand now; every
    film's when `film_ids` is None."""
    ids = None if film_ids is None else list(set(film_ids))
    if ids is not None and not ids:
        return {}
    credits: dict[UUID, list[Credit]] = defaultdict(list)
    people = (
        select(
            FilmCredit.film_id,
            FilmCredit.person_id,
            Person.name,
            FilmCredit.credit_type,
            FilmCredit.job,
            FilmCredit.character,
            FilmCredit.credit_order,
        )
        .join(Person, Person.id == FilmCredit.person_id)
        .where(seed_grade_credit_clause())
    )
    companies = select(
        FilmProductionCompany.film_id, ProductionCompany.id, ProductionCompany.name
    ).join(ProductionCompany, ProductionCompany.id == FilmProductionCompany.company_id)
    if ids is not None:
        people = people.where(FilmCredit.film_id.in_(ids))
        companies = companies.where(FilmProductionCompany.film_id.in_(ids))
    for film_id, pid, name, kind, job, character, order in await session.execute(people):
        credits[film_id].append(Credit(film_id, pid, name, kind, job, character, order))
    for film_id, cid, name in await session.execute(companies):
        credits[film_id].append(Credit(film_id, cid, name, "company"))
    return dict(credits)


async def load_credit_changes(session: AsyncSession) -> dict[UUID, list[CreditChange]]:
    """Every seed-grade credit change and production-company change, by film: what
    `credits_at` rewinds through."""
    changes: dict[UUID, list[CreditChange]] = defaultdict(list)
    for film_id, pid, name, kind, job, change, at in await session.execute(
        select(
            FilmCreditChange.film_id,
            FilmCreditChange.person_id,
            Person.name,
            FilmCreditChange.credit_type,
            FilmCreditChange.job,
            FilmCreditChange.change,
            FilmCreditChange.changed_at,
        ).join(Person, Person.id == FilmCreditChange.person_id)
    ):
        changes[film_id].append(CreditChange(film_id, pid, name, kind, job, change, at))
    for film_id, cid, name, change, at in await session.execute(
        select(
            FilmCompanyChange.film_id,
            ProductionCompany.id,
            ProductionCompany.name,
            FilmCompanyChange.change,
            FilmCompanyChange.changed_at,
        ).join(ProductionCompany, ProductionCompany.id == FilmCompanyChange.company_id)
    ):
        changes[film_id].append(CreditChange(film_id, cid, name, "company", None, change, at))
    return dict(changes)


async def load_tmdb_ids(session: AsyncSession, film_ids: Iterable[UUID]) -> dict[UUID, int | None]:
    ids = list(set(film_ids))
    if not ids:
        return {}
    rows = await session.execute(select(Film.id, Film.tmdb_id).where(Film.id.in_(ids)))
    return {film_id: tmdb_id for film_id, tmdb_id in rows.all()}
