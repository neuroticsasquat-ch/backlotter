"""Score the rule verdicts the link pipeline stored in shadow against the model (NEU-2954).

With `LINK_RULE_REJECT_MODE=shadow` every link run stores what the rule would have decided in
`news.story.link_rule`, and the model still decides the story. The reject side cuts over to
`on` only when, over at least 14 consecutive daily runs in shadow, it clears the bars of spec
§4.4 with every disagreement adjudicated (rule-verdicts spec §4.9, RV-10). This reads those
stored verdicts and scores them. The M1 harness, `measure_rule_verdicts.py`, cannot: it
replays the rule over recomputed candidates and never reads `link_rule`.

The stored-state mapping, the scoring and the export shape are the M1 harness's own
(`upmovies.link.rule_scoring`), so the shadow period is held to the gate M1 measured, and
`build_rule_verdict_review.py` renders its `disagreements.json` unchanged.

It costs no model tokens. Run it against a database refreshed from production
(`task db:refresh`), in the container:

    task shell
    python scripts/score_rule_shadow.py --since 2026-12-14 --until 2026-12-27 --out /tmp/shadow
    python scripts/build_rule_verdict_review.py --in /tmp/shadow --window 2026-12-14/2026-12-27 \
        --rule-commit <sha> > htmlcov/rule-shadow-review.html
    python scripts/score_rule_shadow.py --since 2026-12-14 --until 2026-12-27 --out /tmp/shadow \
        --rulings rulings.json

The window is by `linked_at`, the day the link run stored the verdict, both dates inclusive,
UTC. It writes `report.md`, `disagreements.json` and an empty `undecided_sample.json` (the
review page reads both; the undecided sample is M1's) to `--out`.

**The candidates a disagreement offers for a ruling are the films either verdict names.** The
stored row does not keep the set the model was offered, so the review page cannot show it.
"""

import argparse
import asyncio
import json
import logging
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import Film, FilmCredit, Person
from upmovies.db import SessionLocal
from upmovies.ingest.models import IngestRun, RunRuleVerdictHealth
from upmovies.link.linker import story_dek
from upmovies.link.retrieval.index import IndexedFilm, indexed_film
from upmovies.link.rule import RuleVerdict
from upmovies.link.rule_scoring import (
    REJECT_BARS,
    Excluded,
    Measured,
    Rulings,
    ScoredStory,
    export_row,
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
from upmovies.news.models import Story

# The reject side needs this many consecutive daily runs in shadow before it may cut over
# (spec §4.9, RV-10).
CUTOVER_DAILY_RUNS = 14

# The billed cast a review card shows per film: the three the retrieval index carries, which
# are the ones the rule's person match reads.
_CAST_SHOWN = 3


# --- The window ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Window:
    """`since` to `until`, both UTC days inclusive."""

    since: date
    until: date

    @property
    def start(self) -> datetime:
        return datetime.combine(self.since, time(), tzinfo=UTC)

    @property
    def end(self) -> datetime:
        """The UTC midnight after `until`: the window is `[start, end)`."""
        return datetime.combine(self.until + timedelta(days=1), time(), tzinfo=UTC)

    @property
    def days(self) -> int:
        return (self.until - self.since).days + 1

    def __str__(self) -> str:
        return f"{self.since.isoformat()}/{self.until.isoformat()}"


@dataclass(frozen=True)
class Streak:
    """The longest run of consecutive UTC days with a shadow link run."""

    length: int
    first: date | None
    last: date | None


def longest_streak(days: Iterable[date]) -> Streak:
    """The longest run of consecutive days among `days`. Pure."""
    ordered = sorted(set(days))
    best = Streak(0, None, None)
    start = 0
    for i, day in enumerate(ordered):
        if i and day != ordered[i - 1] + timedelta(days=1):
            start = i
        if i - start + 1 > best.length:
            best = Streak(i - start + 1, ordered[start], day)
    return best


# --- The stored verdicts ------------------------------------------------------------------


def stored_rule_verdict(record: Mapping[str, Any]) -> RuleVerdict:
    """`news.story.link_rule` back as the verdict `decide` returned (rule-verdicts spec §4.8).

    The inverse of `rule.as_record`. An `audit` key, written once the audit sample lands, is
    the model's answer, not the rule's, and is not read."""
    film_id = record.get("film_id")
    return RuleVerdict(
        outcome=record["outcome"],
        film_id=UUID(str(film_id)) if film_id else None,
        rule=record["rule"],
        evidence=dict(record.get("evidence") or {}),
    )


@dataclass(frozen=True)
class StoredStory:
    """The columns this reads of a story with a stored rule verdict."""

    id: UUID
    title: str
    summary: object
    # Whether the feed entry carried a summary key at all, as the M1 harness reads it.
    has_summary: bool
    source: str
    url: str
    fetched_at: datetime
    film_id: UUID | None
    link_status: str
    link_note: str | None
    link_confidence: float | None
    link_rule: Mapping[str, Any]

    @property
    def dek(self) -> str:
        # Through `story_dek` itself, so the review page shows the dek the model was shown.
        raw = {"summary": self.summary} if self.has_summary else {}
        return story_dek(Story(title=self.title, raw=raw))


def measure(
    stories: Iterable[StoredStory],
) -> tuple[list[tuple[StoredStory, Measured]], Counter[tuple[str, str]]]:
    """Each story's stored rule verdict beside its model verdict. Pure.

    A story with no model verdict is counted by `(why, family)` and not scored, exactly as in
    the M1 harness: a zero-candidate rejection (`no-candidates`), a cluster-stage rejection,
    an admin unlink."""
    measured: list[tuple[StoredStory, Measured]] = []
    excluded: Counter[tuple[str, str]] = Counter()
    for story in stories:
        model = model_verdict(
            story.link_status, story.film_id, story.link_note, story.link_confidence
        )
        if isinstance(model, Excluded):
            excluded[(model.why, model.family)] += 1
            continue
        rule = stored_rule_verdict(story.link_rule)
        measured.append((story, Measured(story_id=story.id, rule=rule, model=model)))
    return measured, excluded


def named_films(measured: Measured) -> list[UUID]:
    """The films the two verdicts name, rule first, without repeats."""
    named = [measured.rule.film_id, measured.model.film_id]
    return list(dict.fromkeys(f for f in named if f is not None))


def scored_story(
    story: StoredStory, measured: Measured, films: Mapping[UUID, IndexedFilm]
) -> ScoredStory:
    return ScoredStory(
        measured=measured,
        headline=story.title,
        dek=story.dek,
        source=story.source,
        url=story.url,
        fetched_at=story.fetched_at,
        candidates=tuple(films[f] for f in named_films(measured) if f in films),
    )


# --- The report ---------------------------------------------------------------------------


def format_streak(window: Window, streak: Streak, shadow_days: int) -> str:
    if streak.first is None or streak.last is None:
        return (
            f"**No shadow link run** finished `succeeded` in the window's {window.days} days. "
            f"The reject side needs {CUTOVER_DAILY_RUNS} consecutive daily runs in shadow before "
            "it may cut over (spec §4.9)."
        )
    enough = "enough" if streak.length >= CUTOVER_DAILY_RUNS else "not enough"
    text = (
        f"**{streak.length} consecutive daily link runs** in shadow, "
        f"{streak.first.isoformat()} to {streak.last.isoformat()}: {enough} for the cutover, "
        f"which needs {CUTOVER_DAILY_RUNS} (spec §4.9). {shadow_days} of the window's "
        f"{window.days} days had a shadow link run that finished `succeeded`. A run started "
        "from `/admin/ingest` counts toward its day too: the run table does not tell it from "
        "the scheduled one."
    )
    if (streak.first, streak.last) != (window.since, window.until):
        text += (
            "\n\n**The streak does not span the window**, and the figures below score every "
            "day of the window. To score the cutover's runs alone, rerun with `--since "
            f"{streak.first.isoformat()} --until {streak.last.isoformat()}`."
        )
    return text


def format_report(
    *,
    window: Window,
    measured: Sequence[Measured],
    excluded: Counter[tuple[str, str]],
    without_rule: int,
    streak: Streak,
    shadow_days: int,
    rulings: Rulings | None,
) -> str:
    disagreements = [m for m in measured if is_disagreement(m.rule, m.model)]
    reject_side = sum(1 for m in disagreements if m.rule.outcome == "reject")
    result = score(measured, rulings.rulings if rulings else {})
    sections = [
        "# Rule verdicts in shadow",
        f"`linked_at` from {window.since.isoformat()} through {window.until.isoformat()} UTC. "
        f"**{len(measured)} stories scored**, {sum(excluded.values())} excluded. "
        f"{without_rule} stories linked in the window have no stored rule verdict and are not "
        "read: the mode was `off`, the rule raised on them, or an admin unlink rewrote their "
        "`linked_at`.",
        format_streak(window, streak, shadow_days),
        "## Rule × model",
        format_confusion(measured),
        "## Rules fired",
        format_rules_fired(measured),
        "## Figures",
        format_rulings(rulings, disagreements),
        "Only the reject side is gated: ADR-0033 closed the link side, so its figures are "
        "information only.",
        format_figures(result, REJECT_BARS),
        f"{len(disagreements)} disagreements exported to `disagreements.json`: {reject_side} "
        f"on the reject side, {len(disagreements) - reject_side} on the link side.",
        "## Excluded",
        "Stories with no scoreable model verdict, counted and never scored (spec §4.3). "
        "Zero-candidate rejections are here: the rule decides them, but no model sees them.",
        format_excluded(excluded),
    ]
    return "\n\n".join(sections) + "\n"


# --- Reading ------------------------------------------------------------------------------


async def _stored_stories(session: AsyncSession, window: Window) -> list[StoredStory]:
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
            Story.link_rule,
        )
        .where(
            Story.link_rule.is_not(None),
            Story.linked_at >= window.start,
            Story.linked_at < window.end,
        )
        .order_by(Story.fetched_at, Story.id)
    )
    return [StoredStory(*row) for row in rows.all()]


async def _without_rule(session: AsyncSession, window: Window) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(Story)
            .where(
                Story.link_rule.is_(None),
                Story.linked_at >= window.start,
                Story.linked_at < window.end,
            )
        )
    ) or 0


async def _shadow_run_days(session: AsyncSession, window: Window) -> list[date]:
    """The UTC days on which a link run that wrote a rule-verdict health row succeeded.

    The row is written whenever the mode is not `off` (spec §4.9), so it marks a run with the rule
    active: a shadow run until the reject side is flipped to `on` (NEU-2958), and an `on` run
    after it. The streak is cutover evidence only over a window that ends before the flip."""
    started = (
        await session.scalars(
            select(IngestRun.started_at)
            .join(RunRuleVerdictHealth, RunRuleVerdictHealth.run_id == IngestRun.id)
            .where(
                IngestRun.kind == "link",
                IngestRun.status == "succeeded",
                IngestRun.started_at >= window.start,
                IngestRun.started_at < window.end,
            )
        )
    ).all()
    return [at.astimezone(UTC).date() for at in started]


async def _films(
    session: AsyncSession, film_ids: set[UUID]
) -> tuple[dict[UUID, IndexedFilm], dict[UUID, int]]:
    """The named films as the review page shows them, and their TMDB ids."""
    if not film_ids:
        return {}, {}
    rows = (
        await session.execute(
            select(Film.id, Film.tmdb_id, Film.title, Film.original_title, Film.release_date).where(
                Film.id.in_(film_ids)
            )
        )
    ).all()
    credits = (
        await session.execute(
            select(FilmCredit.film_id, FilmCredit.credit_type, FilmCredit.job, Person.name)
            .join(Person, Person.id == FilmCredit.person_id)
            .where(FilmCredit.film_id.in_(film_ids))
            .order_by(FilmCredit.film_id, FilmCredit.credit_order.asc().nulls_last(), Person.name)
        )
    ).all()
    directors: dict[UUID, list[str]] = {}
    cast: dict[UUID, list[str]] = {}
    for film_id, credit_type, job, name in credits:
        if credit_type == "crew" and job == "Director":
            directors.setdefault(film_id, []).append(name)
        elif credit_type == "cast" and len(cast.setdefault(film_id, [])) < _CAST_SHOWN:
            cast[film_id].append(name)
    films = {
        film_id: indexed_film(
            film_id=film_id,
            title=title,
            original_title=original_title,
            year=release_date.year if release_date else None,
            director=", ".join(directors[film_id]) if film_id in directors else None,
            cast=cast.get(film_id, []),
        )
        for film_id, _, title, original_title, release_date in rows
    }
    return films, {film_id: tmdb_id for film_id, tmdb_id, *_ in rows}


# --- Entry point --------------------------------------------------------------------------


def _write_json(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")


async def _amain(args: argparse.Namespace) -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    window = Window(args.since, args.until)
    if window.until < window.since:
        raise SystemExit("--until is before --since")
    rulings = parse_rulings(json.loads(args.rulings.read_text())) if args.rulings else None

    async with SessionLocal() as session:
        stored = await _stored_stories(session, window)
        without_rule = await _without_rule(session, window)
        shadow_days = await _shadow_run_days(session, window)
        pairs, excluded = measure(stored)
        disagreeing = [(s, m) for s, m in pairs if is_disagreement(m.rule, m.model)]
        films, tmdb_by_film_id = await _films(
            session, {f for _, m in disagreeing for f in named_films(m)}
        )

    report = format_report(
        window=window,
        measured=[m for _, m in pairs],
        excluded=excluded,
        without_rule=without_rule,
        streak=longest_streak(shadow_days),
        shadow_days=len(set(shadow_days)),
        rulings=rulings,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.md").write_text(report)
    _write_json(
        args.out / "disagreements.json",
        [export_row(scored_story(s, m, films), tmdb_by_film_id) for s, m in disagreeing],
    )
    _write_json(args.out / "undecided_sample.json", [])
    print(report)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--since", type=date.fromisoformat, required=True, help="first day, UTC (YYYY-MM-DD)"
    )
    parser.add_argument(
        "--until", type=date.fromisoformat, required=True, help="last day, UTC, inclusive"
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="directory for report.md and the JSON exports"
    )
    parser.add_argument(
        "--rulings", type=Path, default=None, help="rulings.json from the review page"
    )
    asyncio.run(_amain(parser.parse_args()))


if __name__ == "__main__":
    main()
