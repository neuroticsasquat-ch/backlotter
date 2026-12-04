"""Measure what each candidate dormancy window N would do to the working set (NEU-1118).

Read-only, against a prod-refreshed local database. Two halves, both printed as Markdown:

1. **The working set at `--as-of`, per N**, through the production code paths:
   `build_candidate_index` (films indexed, searchable titles, build time),
   `load_seed_person_ids` (seed people) and the refresh phase's two predicates (films in play,
   and how many of them are dormant). N reaches the index builder the way it does in
   production, through `SWEEP_DORMANCY_DAYS`.

2. **A replay of the link stage's last `--days` of stories, per N.** Each story is scored once
   against the full index; a candidate is then dropped for a given N when the film was undated
   and had gone N days without a signal **as of that story's verdict**, counted the way
   `dormant_film_clause` counts, back from midnight of that day. That is the question
   the index answers on the day, which `build_candidate_index(as_of=...)` cannot: its signal
   subqueries are unbounded, so the story's own link would count as the signal that kept its
   film active. A linked story whose film is dropped is a link dormancy would have cost,
   because a film outside the index cannot be offered to the classifier.

The replay holds everything else fixed, so it is a floor on the cost: a link dormancy lost
would not have been there to keep the film active for the next story either.

    docker compose exec -T upmovies-backend \
        python docs/measurements/probe_dormancy.py --as-of 2026-11-14 --days 28
"""

import argparse
import asyncio
import bisect
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from time import perf_counter
from uuid import UUID

sys.path.insert(0, "/app")

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from upmovies.catalog.models import Film, FilmFieldChange  # noqa: E402
from upmovies.catalog.queries import dormant_film_clause, in_play_clause  # noqa: E402
from upmovies.config import get_settings  # noqa: E402
from upmovies.db import SessionLocal  # noqa: E402
from upmovies.ingest.sweep.seeds import load_seed_person_ids  # noqa: E402
from upmovies.link.linker import story_dek  # noqa: E402
from upmovies.link.retrieval.index import CandidateIndex, build_candidate_index  # noqa: E402
from upmovies.link.retrieval.select import select_candidates  # noqa: E402
from upmovies.news.models import Story  # noqa: E402

WINDOWS = (30, 45, 60, 75, 90, 120, 180, 365)
# A link made by the same run is not a signal the film had when the run built its index.
# Link runs are daily and stamp `linked_at` batch by batch, minutes apart.
SAME_RUN = timedelta(hours=12)
_UNCAPPED = 10**9
_BUILD_REPEATS = 3


@dataclass
class ReplayRow:
    """One N's tally over the replayed stories."""

    stories: int = 0
    zero_candidate: int = 0
    saturated: int = 0
    offered: int = 0
    links: int = 0
    links_lost: int = 0
    lost_films: set[UUID] = field(default_factory=set)


def _set_window(days: int) -> None:
    os.environ["SWEEP_DORMANCY_DAYS"] = str(days)
    get_settings.cache_clear()


async def _timed_index(session: AsyncSession, as_of: date) -> tuple[CandidateIndex, int]:
    """The index as production builds it, and the fastest of a few builds in milliseconds."""
    best = None
    index = None
    for _ in range(_BUILD_REPEATS):
        started = perf_counter()
        index = await build_candidate_index(session, as_of=as_of)
        elapsed = round((perf_counter() - started) * 1000)
        best = elapsed if best is None else min(best, elapsed)
    assert index is not None and best is not None
    return index, best


async def working_set(session: AsyncSession, as_of: date) -> None:
    settings = get_settings()
    excluded = settings.tmdb_excluded_statuses
    in_play = in_play_clause(today=as_of, excluded_statuses=excluded)
    films_in_play = (await session.execute(select(func.count()).where(in_play))).scalar_one()

    print(f"## Working set on {as_of}, by N\n")
    print(f"Films in play (released and canceled films excluded): **{films_in_play:,}**.\n")
    print(
        "| N (days) | Dormant | … of which tombstoned | Films indexed | Searchable titles "
        "| Index build (ms) | Seed people |"
    )
    print("|---|---|---|---|---|---|---|")
    for days in WINDOWS:
        _set_window(days)
        index, build_ms = await _timed_index(session, as_of)
        # A film tombstoned as missing from TMDB is already off the daily refresh (NEU-1124),
        # so going dormant saves no request for it.
        dormant, tombstoned = (
            await session.execute(
                select(func.count(), func.count(Film.tmdb_missing_at)).where(
                    in_play, dormant_film_clause(today=as_of, dormancy_days=days)
                )
            )
        ).one()
        seeds = await load_seed_person_ids(
            session, today=as_of, excluded_statuses=excluded, dormancy_days=days
        )
        titles = sum(len(f.titles) for f in index.films)
        print(
            f"| {days} | {dormant:,} | {tombstoned:,} | {index.size:,} | {titles:,} "
            f"| {build_ms:,} | {len(seeds):,} |"
        )
    print()


@dataclass
class FilmSignals:
    """One film's dormancy signals: admission, TMDB changes and story links.

    `visible_from[i]` is when signal `i` starts to count, ascending, and `latest[i]` is the
    most recent signal time among the first `i + 1`. They differ only for a story link, which
    counts from `SAME_RUN` after it was made, so the latest signal visible at a given moment
    is not always the last one in the list."""

    admitted_at: datetime
    visible_from: list[datetime]
    latest: list[datetime]

    def last_before(self, at: datetime) -> datetime:
        """The film's latest signal visible at `at`. The caller has already dropped films
        admitted after `at`, so there always is one: admission."""
        return self.latest[bisect.bisect_right(self.visible_from, at) - 1]


async def _film_signals(session: AsyncSession) -> dict[UUID, FilmSignals]:
    raw: dict[UUID, list[tuple[datetime, datetime]]] = defaultdict(list)
    admitted = dict((await session.execute(select(Film.id, Film.created_at))).all())
    for film_id, created_at in admitted.items():
        raw[film_id].append((created_at, created_at))
    changes = await session.execute(select(FilmFieldChange.film_id, FilmFieldChange.changed_at))
    for film_id, changed_at in changes.all():
        raw[film_id].append((changed_at, changed_at))
    links = await session.execute(
        select(Story.film_id, func.coalesce(Story.linked_at, Story.created_at)).where(
            Story.film_id.is_not(None)
        )
    )
    for film_id, linked_at in links.all():
        raw[film_id].append((linked_at + SAME_RUN, linked_at))

    signals: dict[UUID, FilmSignals] = {}
    for film_id, pairs in raw.items():
        pairs.sort()
        latest: list[datetime] = []
        for _, actual in pairs:
            latest.append(max(actual, latest[-1]) if latest else actual)
        signals[film_id] = FilmSignals(
            admitted_at=admitted[film_id],
            visible_from=[visible for visible, _ in pairs],
            latest=latest,
        )
    return signals


async def _undated_until(session: AsyncSession, horizon: datetime) -> dict[UUID, datetime]:
    """Until when each film was undated: `horizon` if it still is, the time TMDB first gave it
    a date if that was recorded. A film that was never undated is absent."""
    first_dated = dict(
        (
            await session.execute(
                select(FilmFieldChange.film_id, func.min(FilmFieldChange.changed_at))
                .where(
                    FilmFieldChange.field == "release_date",
                    # SQL NULL and JSON null both mean "had no date before this change".
                    func.coalesce(func.jsonb_typeof(FilmFieldChange.old_value), "null") == "null",
                )
                .group_by(FilmFieldChange.film_id)
            )
        ).all()
    )
    until: dict[UUID, datetime] = {}
    for film_id, release_date in (await session.execute(select(Film.id, Film.release_date))).all():
        if release_date is None:
            until[film_id] = horizon
        elif film_id in first_dated:
            until[film_id] = first_dated[film_id]
    return until


def _quiet_days(
    film_id: UUID,
    at: datetime,
    signals: dict[UUID, FilmSignals],
    undated_until: dict[UUID, datetime],
) -> float | None:
    """How long the film had been without a signal for a run judging a story at `at`, or None
    if it was dated then — a dated film is never dormant.

    Counted back from midnight UTC of that day, as `dormant_film_clause` does: it compares the
    last signal with `today - N days`, a date. A film is dormant at N when this exceeds N."""
    until = undated_until.get(film_id)
    if until is None or until < at:
        return None
    run_day = datetime.combine(at.astimezone(UTC).date(), time.min, tzinfo=UTC)
    return (run_day - signals[film_id].last_before(at)) / timedelta(days=1)


async def replay(session: AsyncSession, as_of: date, days: int) -> None:
    settings = get_settings()
    threshold = settings.link_retrieval_threshold
    limit = settings.link_retrieval_max_candidates
    end = datetime.combine(as_of, time.min, tzinfo=UTC)
    start = end - timedelta(days=days)

    _set_window(365)
    index = await build_candidate_index(session, as_of=as_of)
    signals = await _film_signals(session)
    undated_until = await _undated_until(session, end)
    stories = (
        (
            await session.execute(
                select(Story)
                .where(Story.linked_at >= start, Story.linked_at < end)
                .order_by(Story.linked_at, Story.id)
            )
        )
        .scalars()
        .all()
    )

    rows = {n: ReplayRow() for n in WINDOWS}
    not_in_index = 0
    for story in stories:
        at = story.linked_at
        scored = select_candidates(
            index,
            headline=story.title,
            dek=story_dek(story),
            threshold=threshold,
            limit=_UNCAPPED,
        ).scored
        # The index is the snapshot's; a film admitted after this verdict was not in the one
        # the story was scored against.
        quiet = [
            _quiet_days(c.film.film_id, at, signals, undated_until)
            for c in scored
            if signals[c.film.film_id].admitted_at <= at
        ]
        linked = story.film_id is not None and index.film(story.film_id) is not None
        if story.film_id is not None and not linked:
            # Released or canceled between the verdict and the snapshot: no N reaches it.
            not_in_index += 1
        pick_quiet = _quiet_days(story.film_id, at, signals, undated_until) if linked else None
        for n, row in rows.items():
            kept = sum(1 for q in quiet if q is None or q <= n)
            row.stories += 1
            row.zero_candidate += kept == 0
            row.saturated += kept > limit
            row.offered += min(kept, limit)
            if linked:
                row.links += 1
                if pick_quiet is not None and pick_quiet > n:
                    row.links_lost += 1
                    row.lost_films.add(story.film_id)

    print(f"## Replay: stories given a verdict {start.date()} to {as_of - timedelta(days=1)}\n")
    print(
        f"{len(stories):,} stories at T={threshold}, K={limit}. {not_in_index} linked stories "
        "are left out because their film has since left the index for another reason.\n"
    )
    print(
        "| N (days) | Links kept | Links lost | Films losing a link | Cap saturation "
        "| Mean candidates offered | Zero-candidate |"
    )
    print("|---|---|---|---|---|---|---|")
    for n, row in rows.items():
        print(
            f"| {n} | {row.links - row.links_lost:,} | {row.links_lost} "
            f"({100 * row.links_lost / row.links:.1f}%) | {len(row.lost_films)} "
            f"| {100 * row.saturated / row.stories:.1f}% "
            f"| {row.offered / row.stories:.1f} | {row.zero_candidate:,} "
            f"({100 * row.zero_candidate / row.stories:.1f}%) |"
        )
    print()


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=28, help="length of the replayed window")
    args = parser.parse_args()
    async with SessionLocal() as session:
        await working_set(session, args.as_of)
        await replay(session, args.as_of, args.days)


if __name__ == "__main__":
    asyncio.run(main())
