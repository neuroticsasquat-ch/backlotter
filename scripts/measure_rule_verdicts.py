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
    IndexedFilm,
    build_candidate_index,
    build_index,
)
from upmovies.link.retrieval.select import select_candidates
from upmovies.link.rule import RuleVerdict, decide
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


# --- The model verdict, read from the stored columns (spec §4.3) ---------------------------

# What the link stage writes when the model judged the story and declined it. `not-news`
# carries its category after a colon; a bare `not-news` is the model naming none it knows.
_MODEL_REJECTION_NOTES = frozenset({"no-match", "mention", "not-news", "below-floor"})

# The cluster stage rejects a story the model linked and nulls its `film_id`, so the row no
# longer says which film the model chose. A verdict with its film erased cannot be scored.
# The spec's table names four; `release-date-restated` and `release-date-uncorroborated` are
# written by the same release-date branch as `release-date-unchanged`.
_CLUSTER_STAGE_NOTES = frozenset(
    {
        "off-topic",
        "stale-stage",
        "release-date-unchanged",
        "release-date-restated",
        "release-date-uncorroborated",
        "casting-recorded",
    }
)

# An admin unlink (`link/moderation.py`) erases the model's film the same way, by hand.
_ADMIN_UNLINK_NOTE = "manual-unlink"

# Rejections the model never made. `no-candidates` is retrieval's (ADR-0009), `no-decision` a
# batch the model left a story out of. `out-of-list` is the model answering `about` with a
# number naming none of the offered films; the spec's table predates it, and it is excluded
# with these because it names no film and is not a judgement that the story has none.
_NO_MODEL_VERDICT_NOTES = frozenset({"no-candidates", "no-decision", "out-of-list"})

NO_MODEL_VERDICT = "no model verdict"
CLUSTER_STAGE = "cluster stage nulled the model's link"
ADMIN_UNLINK = "an admin unlinked the model's link"
UNRECOGNIZED = "unrecognized stored state"

Outcome = Literal["link", "reject"]


@dataclass(frozen=True)
class ModelVerdict:
    """The verdict the model gave a story, as production stored it."""

    outcome: Outcome
    film_id: UUID | None  # set only when outcome == "link"
    note: str | None
    confidence: float | None


@dataclass(frozen=True)
class Excluded:
    """A story with no scoreable model verdict: counted and reported, never scored.

    `family` groups notes that differ only in their suffix (`stale-stage:*`), so the report
    has one line per reason rather than one per event type."""

    family: str
    why: str


def _note_family(note: str) -> tuple[str, str]:
    """`note` split at its first colon: the family and the family as reported.

    `not-news:interview-quote` is the family `not-news`; `stale-stage:casting` is reported as
    `stale-stage:*`, the spelling the spec's table uses."""
    head, sep, _ = note.partition(":")
    return head, f"{head}:*" if sep else head


def model_verdict(
    link_status: str, film_id: UUID | None, link_note: str | None, confidence: float | None
) -> ModelVerdict | Excluded:
    """A stored story's model verdict, or why it has none (spec §4.3's table).

    Anything the table does not name is excluded as unrecognized rather than guessed at: a
    new note scored as a rejection would move the gate numbers with nothing on the report to
    say why."""
    if link_status == "pending":
        return Excluded(family="pending", why=NO_MODEL_VERDICT)
    if link_status == "linked":
        if film_id is None:
            return Excluded(family="linked without a film", why=UNRECOGNIZED)
        return ModelVerdict(outcome="link", film_id=film_id, note=None, confidence=confidence)
    if link_status != "rejected" or link_note is None:
        return Excluded(family=f"{link_status} / {link_note}", why=UNRECOGNIZED)

    head, family = _note_family(link_note)
    if head in _MODEL_REJECTION_NOTES:
        return ModelVerdict(outcome="reject", film_id=None, note=link_note, confidence=confidence)
    if head in _CLUSTER_STAGE_NOTES:
        return Excluded(family=family, why=CLUSTER_STAGE)
    if link_note == _ADMIN_UNLINK_NOTE:
        return Excluded(family=link_note, why=ADMIN_UNLINK)
    if link_note in _NO_MODEL_VERDICT_NOTES:
        return Excluded(family=link_note, why=NO_MODEL_VERDICT)
    return Excluded(family=link_note, why=UNRECOGNIZED)


# --- Scoring (spec §4.4) -------------------------------------------------------------------


@dataclass(frozen=True)
class Measured:
    """One story's two verdicts: what the rule decides today, and what the model decided."""

    story_id: UUID
    rule: RuleVerdict
    model: ModelVerdict


@dataclass(frozen=True)
class Ruling:
    """A hand ruling on one disagreement, as `rulings.json` carries it (spec §4.5).

    `identity_film_id` says which film a story is about when its truth is a rejection on news
    value; on a link it is the linked film whatever the file says."""

    story_id: UUID
    truth: Outcome
    film_id: UUID | None
    identity_film_id: UUID | None
    note: str | None


@dataclass(frozen=True)
class Truth:
    """What a story's verdict should have been: the model's, unless a ruling overruled it.

    `identity_film_id` is the film the story is about, whatever its news value. A model
    rejection does not record one — the model's `mention` and `not-news` name a film the
    stored row has lost — so only a ruling can supply it."""

    outcome: Outcome
    film_id: UUID | None
    identity_film_id: UUID | None


def truth_for(model: ModelVerdict, ruling: Ruling | None) -> Truth:
    if ruling is not None:
        if ruling.truth == "link":
            return Truth("link", ruling.film_id, ruling.film_id)
        return Truth("reject", None, ruling.identity_film_id)
    if model.outcome == "link":
        return Truth("link", model.film_id, model.film_id)
    return Truth("reject", None, None)


def is_disagreement(rule: RuleVerdict, model: ModelVerdict) -> bool:
    """True when the rule decided and the model answered otherwise, in outcome or in film.

    An undecided story is never a disagreement: the rule declined it, and the model decides
    it as it does today."""
    if rule.outcome == "undecided":
        return False
    return rule.outcome != model.outcome or rule.film_id != model.film_id


@dataclass(frozen=True)
class Ratio:
    numerator: int
    denominator: int

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None

    def __str__(self) -> str:
        value = self.value
        shown = f"{value:.3f}" if value is not None else "—"
        return f"{shown} ({self.numerator}/{self.denominator})"


@dataclass(frozen=True)
class Figures:
    """The six figures of spec §4.4, each kept as its numerator and denominator.

    Four are gated (`BARS`); identity precision and the decided share are reported. The
    decided share is the project's own question — how many verdicts a rule can reach — and is
    what the coverages are a breakdown of."""

    link_survival: Ratio
    reject_coverage: Ratio
    identity_precision: Ratio
    full_precision: Ratio
    link_coverage: Ratio
    decided: Ratio


def figures(pairs: Iterable[tuple[RuleVerdict, Truth]]) -> Figures:
    """Score rule verdicts against their truths. Pure."""
    stories = decided = true_links = true_rejections = 0
    links_rejected = rejections_rejected = rule_links = 0
    identity_right = full_right = links_linked = 0
    for rule, truth in pairs:
        stories += 1
        decided += rule.outcome != "undecided"
        if truth.outcome == "link":
            true_links += 1
            links_rejected += rule.outcome == "reject"
            links_linked += rule.outcome == "link" and rule.film_id == truth.film_id
        else:
            true_rejections += 1
            rejections_rejected += rule.outcome == "reject"
        if rule.outcome == "link":
            rule_links += 1
            identity_right += rule.film_id == truth.identity_film_id
            full_right += truth.outcome == "link" and rule.film_id == truth.film_id
    return Figures(
        link_survival=Ratio(true_links - links_rejected, true_links),
        reject_coverage=Ratio(rejections_rejected, true_rejections),
        identity_precision=Ratio(identity_right, rule_links),
        full_precision=Ratio(full_right, rule_links),
        link_coverage=Ratio(links_linked, true_links),
        decided=Ratio(decided, stories),
    )


def score(measured: Iterable[Measured], rulings: Mapping[UUID, Ruling]) -> Figures:
    """The figures over production stories, each truth adjudicated where a ruling exists."""
    return figures((m.rule, truth_for(m.model, rulings.get(m.story_id))) for m in measured)


# The gated figures and their bars, on the hold-out (spec §4.4, RV-8).
BARS: Mapping[str, float] = {
    "link_survival": 0.99,
    "reject_coverage": 0.50,
    "full_precision": 0.98,
    "link_coverage": 0.50,
}


# --- Rulings (spec §4.5) ----------------------------------------------------------------


@dataclass(frozen=True)
class Rulings:
    """`rulings.json`, as the review page downloads it (M1 shared contracts)."""

    window: str | None
    rule_commit: str | None
    rulings: Mapping[UUID, Ruling]
    # `{story_id, decidable_with_spans, note}` per sampled undecided story (spec §4.6).
    undecided_sample: tuple[Mapping[str, Any], ...] = ()


def _uuid(raw: object) -> UUID | None:
    return UUID(str(raw)) if raw else None


def parse_rulings(data: Mapping[str, Any]) -> Rulings:
    rulings: dict[UUID, Ruling] = {}
    for row in data.get("rulings") or []:
        story_id = UUID(str(row["story_id"]))
        truth = row["truth"]
        if truth not in ("link", "reject"):
            raise ValueError(f"ruling for {story_id}: truth must be 'link' or 'reject'")
        film_id = _uuid(row.get("film_id"))
        if truth == "link" and film_id is None:
            raise ValueError(f"ruling for {story_id}: a 'link' truth needs a film_id")
        rulings[story_id] = Ruling(
            story_id=story_id,
            truth=truth,
            film_id=film_id if truth == "link" else None,
            identity_film_id=_uuid(row.get("identity_film_id")),
            note=row.get("note"),
        )
    return Rulings(
        window=data.get("window"),
        rule_commit=data.get("rule_commit"),
        rulings=rulings,
        undecided_sample=tuple(data.get("undecided_sample") or ()),
    )


# --- Replay -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Replayed:
    """A measured story with what the review page shows of it."""

    measured: Measured
    headline: str
    dek: str
    source: str
    url: str
    fetched_at: datetime
    candidates: tuple[IndexedFilm, ...]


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
        if story.linked_at is None or story.link_note == _ADMIN_UNLINK_NOTE:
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
) -> tuple[list[Replayed], Counter[tuple[str, str]]]:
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
    replayed: list[Replayed] = []
    excluded: Counter[tuple[str, str]] = Counter()
    index: CandidateIndex | None = None
    index_date: date | None = None
    started = run_starts(stored)
    for story in sorted(stored, key=lambda s: (s.offered_on, s.fetched_at, s.id)):
        model = model_verdict(story.link_status, story.film_id, story.link_note, story.link_confidence)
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
            Replayed(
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


def export_row(row: Replayed, tmdb_by_film_id: Mapping[UUID, int]) -> dict[str, Any]:
    """One story in the shape `disagreements.json` and `undecided_sample.json` share."""
    rule, model = row.measured.rule, row.measured.model
    return {
        "story_id": str(row.measured.story_id),
        "headline": row.headline,
        "dek": row.dek,
        "source": row.source,
        "url": row.url,
        "fetched_at": row.fetched_at.isoformat(),
        "candidates": [
            {
                "film_id": str(film.film_id),
                "tmdb_id": tmdb_by_film_id.get(film.film_id),
                "title": film.title,
                "year": film.year,
                "director": film.director,
                "cast": list(film.cast),
            }
            for film in row.candidates
        ],
        "rule": {
            "outcome": rule.outcome,
            "film_id": str(rule.film_id) if rule.film_id else None,
            "rule": rule.rule,
            "evidence": rule.evidence,
        },
        "model": {
            "outcome": model.outcome,
            "film_id": str(model.film_id) if model.film_id else None,
            "note": model.note,
            "confidence": model.confidence,
        },
    }


def undecided_sample(
    rows: Sequence[Replayed],
    *,
    size: int = UNDECIDED_SAMPLE_SIZE,
    seed: int = UNDECIDED_SAMPLE_SEED,
) -> list[Replayed]:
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

_FIGURE_ROWS = (
    ("reject", "link survival", "link_survival"),
    ("reject", "coverage", "reject_coverage"),
    ("link", "identity precision", "identity_precision"),
    ("link", "full precision", "full_precision"),
    ("link", "coverage", "link_coverage"),
    ("—", "decided share", "decided"),
)


def format_figures(result: Figures) -> str:
    lines = ["| side | figure | value | bar |", "|---|---|---|---|"]
    for side, label, name in _FIGURE_ROWS:
        ratio: Ratio = getattr(result, name)
        bar = BARS.get(name)
        if bar is None:
            verdict = "reported"
        elif ratio.value is None:
            verdict = f"≥ {bar:.2f} — no denominator"
        else:
            verdict = f"≥ {bar:.2f} {'✓' if ratio.value >= bar else '✗'}"
        lines.append(f"| {side} | {label} | {ratio} | {verdict} |")
    return "\n".join(lines)


def format_confusion(measured: Sequence[Measured]) -> str:
    """The rule's outcome against the model's, with the film mismatches among the links."""
    cells = Counter((m.rule.outcome, m.model.outcome) for m in measured)
    other_film = sum(
        1
        for m in measured
        if m.rule.outcome == "link" and m.model.outcome == "link" and m.rule.film_id != m.model.film_id
    )
    lines = [
        "| rule \\ model | link | reject | total |",
        "|---|---|---|---|",
    ]
    for outcome in ("link", "reject", "undecided"):
        link, reject = cells[(outcome, "link")], cells[(outcome, "reject")]
        lines.append(f"| {outcome} | {link} | {reject} | {link + reject} |")
    model_links = sum(v for (_, m), v in cells.items() if m == "link")
    model_rejects = sum(v for (_, m), v in cells.items() if m == "reject")
    lines.append(f"| total | {model_links} | {model_rejects} | {len(measured)} |")
    lines.append("")
    lines.append(
        f"Of the {cells[('link', 'link')]} stories both linked, **{other_film}** named a "
        "different film."
    )
    return "\n".join(lines)


def format_excluded(excluded: Counter[tuple[str, str]]) -> str:
    if not excluded:
        return "None."
    lines = ["| why | stored note | stories |", "|---|---|---|"]
    for (why, family), count in sorted(excluded.items(), key=lambda kv: (kv[0][0], -kv[1])):
        lines.append(f"| {why} | `{family}` | {count} |")
    lines.append(f"| **total** | | **{sum(excluded.values())}** |")
    return "\n".join(lines)


def format_rules_fired(measured: Sequence[Measured]) -> str:
    fired = Counter((m.rule.outcome, m.rule.rule) for m in measured)
    lines = ["| outcome | rule | stories |", "|---|---|---|"]
    for (outcome, rule), count in sorted(fired.items()):
        lines.append(f"| {outcome} | `{rule}` | {count} |")
    return "\n".join(lines)


def format_rulings(
    rulings: Rulings | None, disagreements: Sequence[Measured]
) -> str:
    if rulings is None:
        return (
            "No `--rulings`: **the model verdict is the truth** for every story. These figures "
            "are unadjudicated — fit for tuning, not for the gate (spec §4.4)."
        )
    unruled = sum(1 for m in disagreements if m.story_id not in rulings.rulings)
    lines = [
        f"Rulings: window `{rulings.window}`, rule commit `{rulings.rule_commit}`, "
        f"{len(rulings.rulings)} rulings. The truth is the ruling where one exists, else the "
        "model verdict.",
    ]
    if unruled:
        lines.append(
            f"\n**{unruled} of {len(disagreements)} disagreements have no ruling.** Every "
            "held-out disagreement needs one before these figures can gate (RV-7)."
        )
    if rulings.undecided_sample:
        decidable = sum(1 for r in rulings.undecided_sample if r.get("decidable_with_spans"))
        lines.append(
            f"\nUndecided sample: **{decidable} of {len(rulings.undecided_sample)}** would "
            "become decidable with person and organisation spans. The NER milestone opens at "
            "25 or more (RV-13)."
        )
    return "\n".join(lines)


def format_report(
    *,
    split: Split,
    weeks: tuple[Week, ...],
    threshold: float,
    limit: int,
    replayed: Sequence[Replayed],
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
