"""Replay production stories through the link rule and score it against the model (NEU-2947).

Nothing else compares a **rule verdict** with the **model verdict** production acted on, and
without that there are no numbers to tune the rule against or to gate on (project spec
`bl-rule-verdicts-project-spec.md` §4.3).

It costs no model tokens. Run it against a database refreshed from production
(`task db:refresh`), in the container:

    task shell
    python scripts/measure_rule_verdicts.py --split tuning --out /tmp/rule-verdicts --fixture
    python scripts/measure_rule_verdicts.py --split holdout --rulings rulings.json --out /tmp/rv

It writes `report.md`, `disagreements.json` and `undecided_sample.json` to `--out`. The
hold-out is read once, after the rule is frozen (§4.3).
"""

import argparse
import asyncio
import json
import logging
import random
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import Film
from upmovies.config import get_settings
from upmovies.db import SessionLocal
from upmovies.link.linker import story_dek
from upmovies.link.retrieval.index import (
    CandidateIndex,
    build_candidate_index,
    build_index,
)
from upmovies.link.retrieval.select import select_candidates
from upmovies.link.rule import RuleVerdict, decide
from upmovies.link.rule_scoring import (
    ADMIN_UNLINK_NOTE,
    Excluded,
    Figures,
    Measured,
    Rulings,
    ScoredStory,
    Truth,
    export_row,
    figures,
    format_confusion,
    format_excluded,
    format_figures,
    format_rules_fired,
    format_rulings,
    is_disagreement,
    model_verdict,
    parse_rulings,
    score,
)
from upmovies.link.validation import ValidationItem, load_validation_set
from upmovies.news.models import Story

# --- The window (spec §4.3, RV-6) ------------------------------------------------------------

WINDOW_WEEKS = 13
# Weeks 1–9 tune the rule; weeks 10–13 are read once, after it is frozen.
TUNING_WEEKS = 9

Split = Literal["tuning", "holdout"]


@dataclass(frozen=True)
class Week:
    """One Monday-to-Sunday UTC week of the window, by `fetched_at`: `[start, end)`."""

    number: int
    start: datetime
    end: datetime


def measurement_weeks(refreshed: datetime) -> tuple[Week, ...]:
    """The 13 complete Monday-to-Sunday UTC weeks before `refreshed`, oldest first.

    The window ends at the Monday midnight at or before `refreshed`: the week `refreshed`
    falls in is still being fetched, so it is not complete, and a refresh at Monday midnight
    exactly ends the window there."""
    at = refreshed.astimezone(UTC)
    monday = datetime.combine(at.date() - timedelta(days=at.weekday()), time(), tzinfo=UTC)
    first = monday - timedelta(weeks=WINDOW_WEEKS)
    return tuple(
        Week(
            number=n + 1,
            start=first + timedelta(weeks=n),
            end=first + timedelta(weeks=n + 1),
        )
        for n in range(WINDOW_WEEKS)
    )


def split_weeks(weeks: tuple[Week, ...], split: Split) -> tuple[Week, ...]:
    """The weeks one split reads: 1–9 for `tuning`, 10–13 for `holdout`."""
    return weeks[:TUNING_WEEKS] if split == "tuning" else weeks[TUNING_WEEKS:]


# --- Replay -------------------------------------------------------------------------------


def end_of_day(day: date) -> datetime:
    """The UTC midnight after `day`: a cut that keeps everything that happened on it."""
    return datetime.combine(day + timedelta(days=1), time(), tzinfo=UTC)


def without_films_ingested_after(
    index: CandidateIndex, cutoff: datetime, film_ingested_at: Mapping[UUID, datetime]
) -> CandidateIndex:
    """`index` without the films the catalog only gained at or after `cutoff`.

    `as_of` rewinds the active-film filter but not ingestion, so an index built as of a past
    date still holds films added since. A story judged then could not have been offered
    them, and `films_ingested_after` neutralizes them for the same reason. They are dropped
    before selection rather than after it, so the cap fills from films that existed."""
    later = {film_id for film_id, at in film_ingested_at.items() if at >= cutoff}
    if not any(f.film_id in later for f in index.films):
        return index
    return build_index(f for f in index.films if f.film_id not in later)


@dataclass(frozen=True)
class _StoredStory:
    """The columns the replay reads, without the rest of the feed entry in `raw`."""

    id: UUID
    title: str
    summary: object
    # Whether the feed entry carried a summary key at all. `raw["summary"]` reads a missing
    # key and a JSON null alike as None, and `story_dek` tells them apart ("" against "None").
    has_summary: bool
    source: str
    url: str
    fetched_at: datetime
    film_id: UUID | None
    link_status: str
    link_note: str | None
    link_confidence: float | None
    linked_at: datetime | None

    @property
    def offered_on(self) -> date:
        """The day the link stage judged the story, whose catalog it was offered.

        `linked_at`, which the link stage writes on every verdict it reaches. The one later
        writer is an admin unlink (`link/moderation.py`), and those stories are excluded. A
        story is often fetched one day and linked the next, after the daily chain has
        ingested the very film it reports, so indexed as of `fetched_at` the replay missed
        it (NEU-2949). `fetched_at` is the fallback for a row with no `linked_at`."""
        return (self.linked_at or self.fetched_at).astimezone(UTC).date()

    @property
    def dek(self) -> str:
        # Through `story_dek` itself, so the rule reads the dek the model was shown.
        raw = {"summary": self.summary} if self.has_summary else {}
        return story_dek(Story(title=self.title, raw=raw))


async def _stored_stories(
    session: AsyncSession, start: datetime, end: datetime
) -> list[_StoredStory]:
    rows = await session.execute(
        select(
            Story.id,
            Story.title,
            Story.raw["summary"],
            Story.raw.has_key("summary"),
            Story.source,
            Story.url,
            Story.fetched_at,
            Story.film_id,
            Story.link_status,
            Story.link_note,
            Story.link_confidence,
            Story.linked_at,
        )
        .where(Story.fetched_at >= start, Story.fetched_at < end)
        .order_by(Story.fetched_at, Story.id)
    )
    return [_StoredStory(*row) for row in rows.all()]


def run_starts(stored: Iterable[_StoredStory]) -> dict[date, datetime]:
    """When each day's link run began, as the earliest `linked_at` among the stories it
    judged. An admin unlink rewrites `linked_at` at any hour, so those rows are not read."""
    starts: dict[date, datetime] = {}
    for story in stored:
        if story.linked_at is None or story.link_note == ADMIN_UNLINK_NOTE:
            continue
        day = story.offered_on
        starts[day] = min(story.linked_at, starts.get(day, story.linked_at))
    return starts


async def replay(
    session: AsyncSession,
    weeks: tuple[Week, ...],
    *,
    threshold: float,
    limit: int,
    film_ingested_at: Mapping[UUID, datetime],
) -> tuple[list[ScoredStory], Counter[tuple[str, str]]]:
    """Every story in `weeks` with a model verdict, replayed through the rule.

    Returns the replayed stories and the excluded ones counted by `(why, family)`.

    The window is by `fetched_at`; the catalog is the one the link stage offered. Candidates
    come from the production selector at the production T and K, over an index as of the day
    the story was linked (`_StoredStory.offered_on`): one index per distinct day, so the
    stories are replayed in that order and returned in `fetched_at` order.

    The catalog is cut at that day's link run (`run_starts`): status and release date are
    rewound to it (`history_at`), and films ingested after it are dropped. TMDB changes
    land while a run is still linking (a film marked `Released` at 09:12 by a run that
    started at 09:02), and without the rewind a film released since the story was news is
    missing from the replay altogether. If a day had two link runs, the second is replayed
    against the first's catalog. The measurement note gives what each part of this fixed
    (NEU-2949)."""
    stored = await _stored_stories(session, weeks[0].start, weeks[-1].end)
    replayed: list[ScoredStory] = []
    excluded: Counter[tuple[str, str]] = Counter()
    index: CandidateIndex | None = None
    index_date: date | None = None
    started = run_starts(stored)
    for story in sorted(stored, key=lambda s: (s.offered_on, s.fetched_at, s.id)):
        model = model_verdict(
            story.link_status, story.film_id, story.link_note, story.link_confidence
        )
        if isinstance(model, Excluded):
            excluded[(model.why, model.family)] += 1
            continue
        offered_on = story.offered_on
        if index is None or offered_on != index_date:
            run_start = started.get(offered_on)
            index = without_films_ingested_after(
                await build_candidate_index(session, as_of=offered_on, history_at=run_start),
                run_start or end_of_day(offered_on),
                film_ingested_at,
            )
            index_date = offered_on
        dek = story.dek
        candidates = select_candidates(
            index, headline=story.title, dek=dek, threshold=threshold, limit=limit
        )
        replayed.append(
            ScoredStory(
                measured=Measured(
                    story_id=story.id, rule=decide(story.title, dek, candidates), model=model
                ),
                headline=story.title,
                dek=dek,
                source=story.source,
                url=story.url,
                fetched_at=story.fetched_at,
                candidates=tuple(c.film for c in candidates.candidates),
            )
        )
    replayed.sort(key=lambda r: (r.fetched_at, r.measured.story_id))
    return replayed, excluded


# --- Exports (M1 shared contracts) --------------------------------------------------------

UNDECIDED_SAMPLE_SIZE = 100
# Fixed, so the sample a rule produces is the sample the review page shows (spec §4.6).
UNDECIDED_SAMPLE_SEED = 2947


def undecided_sample(
    rows: Sequence[ScoredStory],
    *,
    size: int = UNDECIDED_SAMPLE_SIZE,
    seed: int = UNDECIDED_SAMPLE_SEED,
) -> list[ScoredStory]:
    """`size` undecided stories drawn with a fixed seed, in `fetched_at` order.

    Drawn from the stories sorted by id, so the draw depends on which stories are
    undecided and not on the order the database returned them in."""
    undecided = sorted(
        (r for r in rows if r.measured.rule.outcome == "undecided"),
        key=lambda r: str(r.measured.story_id),
    )
    drawn = random.Random(seed).sample(undecided, min(size, len(undecided)))
    return sorted(drawn, key=lambda r: (r.fetched_at, str(r.measured.story_id)))


# --- The fixture check (spec §4.4) --------------------------------------------------------

DEFAULT_FIXTURE = "tests/fixtures/link/validation_set.json"


def fixture_truth(item: ValidationItem, film_by_tmdb: Mapping[int, UUID]) -> Truth:
    """A labeled item's truth, in the model verdict's terms.

    `about` is the identity. It is a true link only when it is production news: an item
    labeled not production news is about its film and still a rejection, which is the split
    identity precision and full precision are there to tell apart."""
    if item.relation != "about" or item.expected_film_tmdb_id is None:
        return Truth("reject", None, None)
    film = film_by_tmdb.get(item.expected_film_tmdb_id)
    if item.is_production_news is False:
        return Truth("reject", None, film)
    return Truth("link", film, film)


@dataclass(frozen=True)
class FixtureCheck:
    path: str
    as_of: date
    figures: Figures
    scored: int
    # `about` items whose film this catalog does not index as of `as_of`.
    unreachable: int


async def fixture_check(
    session: AsyncSession,
    path: str,
    *,
    threshold: float,
    limit: int,
    film_ingested_at: Mapping[UUID, datetime],
    film_by_tmdb: Mapping[int, UUID],
) -> FixtureCheck:
    """The rule scored against the labeled fixture at its pinned date.

    An `about` item whose film the index does not hold is left out rather than scored: no
    rule can link a film that is never offered, so counting it would measure the database's
    catalog, not the rule. `tune_retrieval.py` drops such picks for the same reason. The
    count is reported, and on a database refreshed from production it should be near zero."""
    validation = load_validation_set(path)
    as_of = validation.as_of_date or datetime.now(UTC).date()
    index = without_films_ingested_after(
        await build_candidate_index(session, as_of=as_of), end_of_day(as_of), film_ingested_at
    )
    pairs: list[tuple[RuleVerdict, Truth]] = []
    unreachable = 0
    for item in validation.items:
        truth = fixture_truth(item, film_by_tmdb)
        if item.relation == "about" and (
            truth.identity_film_id is None or index.film(truth.identity_film_id) is None
        ):
            unreachable += 1
            continue
        dek = story_dek(Story(title=item.title, raw={"summary": item.summary}))
        candidates = select_candidates(
            index, headline=item.title, dek=dek, threshold=threshold, limit=limit
        )
        pairs.append((decide(item.title, dek, candidates), truth))
    return FixtureCheck(
        path=path, as_of=as_of, figures=figures(pairs), scored=len(pairs), unreachable=unreachable
    )


# --- The report ---------------------------------------------------------------------------


def format_report(
    *,
    split: Split,
    weeks: tuple[Week, ...],
    threshold: float,
    limit: int,
    replayed: Sequence[ScoredStory],
    excluded: Counter[tuple[str, str]],
    rulings: Rulings | None,
    fixture: FixtureCheck | None,
) -> str:
    measured = [r.measured for r in replayed]
    disagreements = [m for m in measured if is_disagreement(m.rule, m.model)]
    undecided = sum(1 for m in measured if m.rule.outcome == "undecided")
    result = score(measured, rulings.rulings if rulings else {})
    first, last = weeks[0], weeks[-1]
    sections = [
        f"# Rule verdicts — {split}",
        f"Weeks {first.number}–{last.number} of 13: `fetched_at` in "
        f"[{first.start.date().isoformat()}, {last.end.date().isoformat()}) UTC. Candidates "
        f"at T={threshold}, K={limit}, from the catalog as its day's link run read it. "
        f"**{len(measured)} stories scored**, {sum(excluded.values())} excluded.",
    ]
    if split == "holdout":
        sections.append(
            "The hold-out is read once, after the rule is frozen. A rule change after reading "
            "it voids the result and moves the window forward (spec §4.3)."
        )
    sections += [
        "## Rule × model",
        format_confusion(measured),
        "## Rules fired",
        format_rules_fired(measured),
        "## Figures",
        format_rulings(rulings, disagreements),
        format_figures(result),
        f"{len(disagreements)} disagreements exported to `disagreements.json`; "
        f"{min(undecided, UNDECIDED_SAMPLE_SIZE)} of {undecided} undecided stories sampled to "
        f"`undecided_sample.json` (seed {UNDECIDED_SAMPLE_SEED}).",
        "## Excluded",
        "Stories with no scoreable model verdict, counted and never scored (spec §4.3).",
        format_excluded(excluded),
    ]
    if fixture is not None:
        sections += [
            "## Fixture check",
            f"`{fixture.path}`: {fixture.scored} items scored against the catalog as of "
            f"{fixture.as_of.isoformat()}; {fixture.unreachable} `about` items left out because "
            "this catalog does not index their film then. A secondary check; it does not gate "
            "(spec §4.4).",
            format_figures(fixture.figures),
        ]
    return "\n\n".join(sections) + "\n"


# --- Entry point --------------------------------------------------------------------------


async def _film_dates(session: AsyncSession) -> tuple[dict[UUID, int], dict[UUID, datetime]]:
    """Each film's TMDB id, and when the catalog first held it."""
    rows = (await session.execute(select(Film.id, Film.tmdb_id, Film.created_at))).all()
    return (
        {film_id: tmdb_id for film_id, tmdb_id, _ in rows},
        {film_id: created for film_id, _, created in rows},
    )


def _write_json(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")


async def _amain(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = get_settings()
    threshold = settings.link_retrieval_threshold
    limit = settings.link_retrieval_max_candidates
    rulings = parse_rulings(json.loads(args.rulings.read_text())) if args.rulings else None

    async with SessionLocal() as session:
        refreshed = args.until or await session.scalar(select(func.max(Story.fetched_at)))
        if refreshed is None:
            raise SystemExit("news.story is empty: refresh the database first (task db:refresh)")
        weeks = split_weeks(measurement_weeks(refreshed), args.split)
        tmdb_by_film_id, film_ingested_at = await _film_dates(session)
        replayed, excluded = await replay(
            session, weeks, threshold=threshold, limit=limit, film_ingested_at=film_ingested_at
        )
        fixture = None
        if args.fixture:
            fixture = await fixture_check(
                session,
                args.fixture,
                threshold=threshold,
                limit=limit,
                film_ingested_at=film_ingested_at,
                film_by_tmdb={tmdb: film for film, tmdb in tmdb_by_film_id.items()},
            )

    report = format_report(
        split=args.split,
        weeks=weeks,
        threshold=threshold,
        limit=limit,
        replayed=replayed,
        excluded=excluded,
        rulings=rulings,
        fixture=fixture,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.md").write_text(report)
    _write_json(
        args.out / "disagreements.json",
        [
            export_row(r, tmdb_by_film_id)
            for r in replayed
            if is_disagreement(r.measured.rule, r.measured.model)
        ],
    )
    _write_json(
        args.out / "undecided_sample.json",
        [export_row(r, tmdb_by_film_id) for r in undecided_sample(replayed)],
    )
    print(report)


def _instant(raw: str) -> datetime:
    """An ISO timestamp as an aware instant, UTC if naive."""
    parsed = datetime.fromisoformat(raw)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--split", choices=("tuning", "holdout"), required=True)
    parser.add_argument(
        "--out", type=Path, required=True, help="directory for report.md and the JSON exports"
    )
    parser.add_argument(
        "--rulings", type=Path, default=None, help="rulings.json from the review page"
    )
    parser.add_argument(
        "--fixture",
        nargs="?",
        const=DEFAULT_FIXTURE,
        default=None,
        help=f"also score the rule against a labeled fixture (default {DEFAULT_FIXTURE})",
    )
    parser.add_argument(
        "--until",
        type=_instant,
        default=None,
        help="when the database was refreshed (ISO timestamp, UTC if naive); default: the "
        "newest story's fetched_at",
    )
    asyncio.run(_amain(parser.parse_args()))


if __name__ == "__main__":
    main()
