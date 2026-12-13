"""Replay a window of production stories through an arrangement, day by day (NEU-3036).

Nothing else can say what the pipeline would have published under a different arrangement:
each stage has its own validator and its own metric. This replays the link and cluster stages
end to end on a scratch copy of the local database, so `apply_cluster_decisions` shapes the
events as it does in production, and writes what was published (NEU-3031 spec § *The replay*).

**This costs real API tokens.** Run it in the container, against a database refreshed from
production (`task db:refresh`):

    task shell
    python scripts/replay_arrangement.py --arrangement today --from 2026-11-30 --to 2026-12-01

The window is `[--from, --to)` in UTC days by `fetched_at`; `--to` defaults to the day after
`--from`. It writes three files to `--out` (default `replays/<arrangement>_<from>_<to>/`):

- `events.jsonl`: one row per **published event**, an event the replay created or attached
  one of the window's stories to, with the window's story URLs in it.
- `replies.jsonl`: every model call, with its raw reply, tokens and cost.
- `summary.json`: counts, spend, and the sanity check below.

`--link-only` skips the cluster calls, for the sanity check: link verdicts do not depend on
clustering, so they are the same, and no event is published.

**How it replays.** It copies the `upmovies` database to `<name>_replay` (`CREATE DATABASE …
TEMPLATE`, which first ends the idle connections the dev servers hold on it) and never writes
the original. In the copy it rewinds to the window's start: events created on or after it are
deleted, every story fetched on or after it is reset to `pending` with no film, no event and no
extracted mentions. Then for each day it builds the candidate index as `measure_rule_verdicts.py`
does, links the day's stories in batches with the existing link functions and that day's date,
and clusters each film with linked, unclustered stories with `cluster_film_events`, whose apply
runs the dedup, `casting-recorded`, stale-stage and re-route rules.

**Hold-out guard.** A window reaching 2026-12-07 00:00 UTC or later is refused unless
`--hold-out` is given. NEU-3037 never passes it (spec D-3031.11).

**Not replayed:** summarize, resolve, the rule audit sample, and stories with no candidates
beyond rejecting them as production does (ADR-0009). **Known approximations,** the same for
every arrangement: the catalog `apply_cluster_decisions` reads is today's, not the day's; an
existing event's `occurred_at` is today's; one replayed day stands for that day's several runs;
catalog events carded during the window are deleted with the rest and not recreated; an event
created before the window keeps what the window did to it since (a `subject_key` extended, a
confidence raised, a `superseded` status).

**Which day a story replays on** is the day production's link run judged it (`linked_at`),
clamped into the window, so it is offered that day's catalog with that day's date; a story
production never judged goes on its fetch day. Each day links the stories due by then that are
still pending and were published within `recency_days` of that day's run, as production
selects them.

**Sanity check, reported and not gated:** how many of the replay's link verdicts match the
verdict production stored, over the stories production's model decided.
"""

import argparse
import asyncio
import json
import logging
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal, TextIO
from uuid import UUID

from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from upmovies.catalog.models import Film
from upmovies.config import Settings, get_settings
from upmovies.link.cluster import cluster_film_events
from upmovies.link.linker import (
    RULE_REJECT_NOTE,
    StoryCandidates,
    apply_rule_rejections,
    link_retrieval_story_batch,
    reject_zero_candidate_stories,
    story_dek,
)
from upmovies.link.retrieval.index import CandidateIndex, build_candidate_index, build_index
from upmovies.link.retrieval.select import select_candidates
from upmovies.link.rule import decide
from upmovies.link.rule_scoring import ADMIN_UNLINK_NOTE, Excluded, model_verdict
from upmovies.llm import CallLog, Completer, Gateway
from upmovies.llm.pricing import price, rates_for
from upmovies.llm.types import CallResult
from upmovies.news.models import Event, EventStory, Story, StoryEntity, StoryPerson

log = logging.getLogger("replay")

# --- Arrangements (spec § *The replay*) ----------------------------------------------------

RuleReject = Literal["off", "on", "as-production"]


@dataclass(frozen=True)
class Arrangement:
    """One named arrangement the harness replays: which pre-model steps run, which calls are
    made with which model, and every threshold."""

    name: str
    link_provider: str
    link_model: str
    cluster_provider: str
    cluster_model: str
    batch_size: int
    floor: float
    threshold: float
    limit: int
    attach_limit: int
    cluster_max_tokens: int
    dedup_days: int
    release_change_window_days: int
    story_confirm_days: int
    # A story published more than this many days before a run is never linked by it.
    recency_days: int
    # `as-production` turns the reject side on for a day when production had it on that day,
    # read off the stored rule rejections. `shadow` changes no outcome, so it replays as `off`.
    rule_reject: RuleReject


# Production's values: `docker-compose.prod.yml`'s fallbacks where it passes a setting, the
# code default where it does not. `test_replay_arrangement.py` holds the two in step.
TODAY = Arrangement(
    name="today",
    link_provider="deepinfra",
    link_model="deepseek-ai/DeepSeek-V4-Flash",
    cluster_provider="anthropic",
    cluster_model="claude-opus-5-5",
    batch_size=10,
    floor=0.7,
    threshold=0.5,
    limit=47,
    attach_limit=25,
    cluster_max_tokens=8192,
    dedup_days=14,
    release_change_window_days=14,
    story_confirm_days=14,
    recency_days=4,
    rule_reject="as-production",
)

ARRANGEMENTS: dict[str, Arrangement] = {a.name: a for a in (TODAY,)}

# --- The window and the hold-out guard (spec D-3031.3, D-3031.11) --------------------------

HOLD_OUT_START = datetime(2026, 12, 7, tzinfo=UTC)


class HoldOutRefused(ValueError):
    pass


def check_window(start: date, end: date, *, hold_out: bool) -> None:
    """Refuse a window reaching the hold-out without `--hold-out`, then an empty one.

    The window is `[start, end)` in UTC days, so it reaches the hold-out when it ends after
    `HOLD_OUT_START`'s midnight; one ending exactly there holds no hold-out story. The guard is
    checked first, so a hold-out `--from` is refused as such whatever `--to` says."""
    reaches = day_start(start) >= HOLD_OUT_START or day_start(end) > HOLD_OUT_START
    if not hold_out and reaches:
        raise HoldOutRefused(
            f"hold-out guard: the window [{start}, {end}) reaches stories fetched on or after "
            f"{HOLD_OUT_START.isoformat()}, the hold-out (NEU-3031 spec D-3031.3). Pass "
            "--hold-out only for the hold-out reading (NEU-3038)."
        )
    if end <= start:
        raise ValueError(f"empty window: --to {end} is not after --from {start}")


def day_start(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=UTC)


def window_days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=n) for n in range((end - start).days)]


def end_of_day(day: date) -> datetime:
    """The UTC midnight after `day`."""
    return day_start(day + timedelta(days=1))


# --- The day's catalog --------------------------------------------------------------------
# As `measure_rule_verdicts.py` builds it (NEU-2949). Copied rather than imported: a script run
# by path, as this one is, cannot import another from `scripts/`.


def without_films_ingested_after(
    index: CandidateIndex, cutoff: datetime, film_ingested_at: Mapping[UUID, datetime]
) -> CandidateIndex:
    """`index` without the films the catalog only gained at or after `cutoff`.

    `as_of` rewinds the active-film filter but not ingestion, so an index built as of a past
    date still holds films added since. A story judged then could not have been offered them.
    They are dropped before selection rather than after it, so the cap fills from films that
    existed."""
    later = {film_id for film_id, at in film_ingested_at.items() if at >= cutoff}
    if not any(f.film_id in later for f in index.films):
        return index
    return build_index(f for f in index.films if f.film_id not in later)


# --- What production stored, read before the rewind -------------------------------------


@dataclass(frozen=True)
class StoredVerdict:
    """A window story's link columns as production stored them."""

    story_id: UUID
    url: str
    fetched_at: datetime
    published_at: datetime | None
    link_status: str
    film_id: UUID | None
    link_note: str | None
    link_confidence: float | None
    linked_at: datetime | None


async def stored_verdicts(session: AsyncSession, start: datetime) -> list[StoredVerdict]:
    rows = await session.execute(
        select(
            Story.id,
            Story.url,
            Story.fetched_at,
            Story.published_at,
            Story.link_status,
            Story.film_id,
            Story.link_note,
            Story.link_confidence,
            Story.linked_at,
        ).where(Story.fetched_at >= start)
    )
    return [StoredVerdict(*row) for row in rows.all()]


def run_starts(stored: Iterable[StoredVerdict]) -> dict[date, datetime]:
    """When each day's link run began, as the earliest `linked_at` that day: the instant the
    candidate index is rewound to, as `measure_rule_verdicts.py` does. An admin unlink rewrites
    `linked_at` at any hour, so those rows are not read."""
    starts: dict[date, datetime] = {}
    for story in stored:
        if story.linked_at is None or story.link_note == ADMIN_UNLINK_NOTE:
            continue
        day = story.linked_at.astimezone(UTC).date()
        starts[day] = min(story.linked_at, starts.get(day, story.linked_at))
    return starts


def rule_reject_days(stored: Iterable[StoredVerdict]) -> set[date]:
    """The days on which production's link run rejected a story by rule, so had the reject
    side on."""
    return {
        s.linked_at.astimezone(UTC).date()
        for s in stored
        if s.linked_at is not None
        and s.link_note is not None
        and s.link_note.startswith(f"{RULE_REJECT_NOTE}:")
    }


def replay_days(stored: Iterable[StoredVerdict], first: date, last: date) -> dict[UUID, date]:
    """The day each story is replayed on: the day production's link run judged it.

    A story fetched after a day's run is linked by the next day's, against that day's catalog
    and with that day's date in its prompt, as `measure_rule_verdicts.py` replays it
    (NEU-2949). A story production never judged, or one an admin unlinked since, goes on its
    fetch day. Clamped to `[first, last]`: a story fetched on the window's last day and linked
    the day after is replayed on the last day."""
    days: dict[UUID, date] = {}
    for s in stored:
        at = s.linked_at if s.linked_at is not None and s.link_note != ADMIN_UNLINK_NOTE else None
        day = (at or s.fetched_at).astimezone(UTC).date()
        days[s.story_id] = min(max(day, first), last)
    return days


# --- The sanity check -----------------------------------------------------------------------


@dataclass
class VerdictCheck:
    """The replay's link verdicts against production's, over stories production's model
    decided. A cluster-stage rejection, a zero-candidate one, an admin unlink and a story still
    pending have no model verdict to compare (`rule_scoring.model_verdict`)."""

    compared: int = 0
    matched: int = 0
    outcomes: Counter[str] = field(default_factory=Counter)
    not_compared: Counter[str] = field(default_factory=Counter)


def compare_verdicts(
    stored: Iterable[StoredVerdict], replayed: Mapping[UUID, UUID | None]
) -> VerdictCheck:
    """`replayed` maps each story the replay decided to the film it linked, None for a reject."""
    check = VerdictCheck()
    for story in stored:
        production = model_verdict(
            story.link_status, story.film_id, story.link_note, story.link_confidence
        )
        if isinstance(production, Excluded):
            check.not_compared[f"production: {production.family}"] += 1
            continue
        if story.story_id not in replayed:
            check.not_compared["replay: undecided"] += 1
            continue
        film = replayed[story.story_id]
        check.compared += 1
        if production.outcome == "reject":
            outcome = "both reject" if film is None else "production rejects, replay links"
        elif film is None:
            outcome = "production links, replay rejects"
        else:
            outcome = "same film" if film == production.film_id else "different films"
        check.outcomes[outcome] += 1
        check.matched += outcome in ("both reject", "same film")
    return check


# --- The scratch database -----------------------------------------------------------------


def scratch_url(source: URL) -> URL:
    name = f"{source.database}_replay"
    if name == source.database:
        raise ValueError("the scratch database must not be the source")
    return source.set(database=name)


async def create_scratch(source: URL, scratch: URL) -> None:
    """Copy `source` to `scratch` as a template. Postgres copies a template only while nothing
    else is connected to it, so the dev servers' idle pooled connections are ended first; they
    reconnect on their next use (`pool_pre_ping`). A busy connection is never ended."""
    admin = create_async_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    src, dst = _ident(source.database), _ident(scratch.database)
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {dst} WITH (FORCE)"))
            ended = await conn.scalar(
                text(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid() AND state = 'idle'"
                ),
                {"db": source.database},
            )
            if ended:
                log.info("ended %d idle connection(s) to %s to copy it", ended, source.database)
            try:
                await conn.execute(text(f"CREATE DATABASE {dst} TEMPLATE {src}"))
            except DBAPIError as exc:
                raise SystemExit(
                    f"could not copy {source.database}: {exc.orig}. Something is using it; "
                    "wait for it to finish and run again."
                ) from exc
    finally:
        await admin.dispose()


async def drop_scratch(source: URL, scratch: URL) -> None:
    admin = create_async_engine(source.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(
                text(f"DROP DATABASE IF EXISTS {_ident(scratch.database)} WITH (FORCE)")
            )
    finally:
        await admin.dispose()


def _ident(name: str | None) -> str:
    if not name:
        raise ValueError("database URL names no database")
    return '"' + name.replace('"', '""') + '"'


async def rewind(session: AsyncSession, start: datetime) -> None:
    """Set the copy back to the window's start: no event created since, and every story
    fetched since undecided, in no event, with no extracted mention."""
    later = select(Story.id).where(Story.fetched_at >= start)
    bulk = {"synchronize_session": False}
    await session.execute(delete(Event).where(Event.created_at >= start), execution_options=bulk)
    for table in (EventStory, StoryPerson, StoryEntity):
        await session.execute(
            delete(table).where(table.story_id.in_(later)), execution_options=bulk
        )
    await session.execute(
        update(Story)
        .where(Story.fetched_at >= start)
        .values(
            link_status="pending",
            film_id=None,
            link_confidence=None,
            linked_at=None,
            link_note=None,
            link_decided_by=None,
            link_rule=None,
        ),
        execution_options=bulk,
    )
    await session.commit()


async def row_counts(url: URL) -> dict[str, int]:
    """`news.event` and `news.story` row counts, read on an engine of its own so no pooled
    connection to the source is left open to block the copy."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return {
                "news.event": await conn.scalar(select(func.count()).select_from(Event)) or 0,
                "news.story": await conn.scalar(select(func.count()).select_from(Story)) or 0,
            }
    finally:
        await engine.dispose()


# --- The replies file -----------------------------------------------------------------------


class Replies:
    """Appends every model call to `replies.jsonl` as it returns, so a crash keeps them."""

    def __init__(self, out: TextIO, rates: Mapping[tuple[str, str], Any]):
        self._out = out
        self._rates = rates
        self.cost: dict[str, float] = {}
        self.calls = Counter[str]()

    def write(
        self,
        results: Sequence[CallResult],
        *,
        day: date,
        stage: str,
        provider: str,
        model: str,
        **context: object,
    ) -> None:
        for result in results:
            cost = price(result.usage, self._rates[provider, model], batch=False)
            self.cost[stage] = self.cost.get(stage, 0.0) + cost
            self.calls[stage] += 1
            row = {
                "day": day.isoformat(),
                "stage": stage,
                "provider": provider,
                "model": model,
                **context,
                "ok": result.ok,
                "error_type": result.error_type,
                "parse_ok": result.parse_ok,
                "truncated": result.truncated,
                "attempts": result.attempts,
                "latency_ms": result.latency_ms,
                "usage": asdict(result.usage),
                "cost_usd": round(cost, 6),
                "text": result.text,
            }
            self._out.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self._out.flush()


# --- The day loop ----------------------------------------------------------------------


@dataclass
class Tally:
    link_batches: int = 0
    link_batches_failed: int = 0
    zero_candidate: int = 0
    rule_rejected: int = 0
    cluster_films: int = 0
    cluster_films_failed: int = 0


async def replay_day(
    factory: async_sessionmaker[AsyncSession],
    gateway: Gateway,
    arrangement: Arrangement,
    *,
    day: date,
    run_at: datetime,
    story_days: Mapping[UUID, date],
    index: CandidateIndex,
    rule_on: bool,
    replies: Replies,
    verdicts: dict[UUID, UUID | None],
    tally: Tally,
    link_only: bool = False,
) -> None:
    """Link the day's stories, then cluster every film with linked, unclustered stories.

    The day's stories are those `replay_days` puts on it or before it and still pending,
    published within the recency window of `run_at`, as `run_link_ingest` selects them. A story
    whose batch failed stays `pending` and is linked again the next day, as it would be by
    production's next run; a film whose cluster call failed is clustered again too."""
    due = [story_id for story_id, d in story_days.items() if d <= day]
    async with factory() as s:
        pending = (
            await s.scalars(
                select(Story.id)
                .where(
                    Story.id.in_(due),
                    Story.link_status == "pending",
                    func.coalesce(Story.published_at, Story.fetched_at)
                    >= run_at - timedelta(days=arrangement.recency_days),
                )
                .order_by(Story.fetched_at, Story.id)
            )
        ).all()

    link = gateway.for_stage("link")
    for i in range(0, len(pending), arrangement.batch_size):
        await _link_batch(
            factory,
            link,
            arrangement,
            story_ids=pending[i : i + arrangement.batch_size],
            day=day,
            index=index,
            rule_on=rule_on,
            replies=replies,
            verdicts=verdicts,
            tally=tally,
        )
    if link_only:
        return

    async with factory() as s:
        film_ids = sorted(
            (
                await s.scalars(
                    select(Story.film_id)
                    .where(
                        Story.link_status == "linked",
                        Story.film_id.is_not(None),
                        ~exists().where(EventStory.story_id == Story.id),
                    )
                    .distinct()
                )
            ).all(),
            key=str,
        )
    cluster = gateway.for_stage("cluster")
    for film_id in film_ids:
        if film_id is None:
            continue
        calls = CallLog()
        tally.cluster_films += 1
        try:
            async with factory() as s:
                await cluster_film_events(
                    s,
                    client=cluster,
                    model=arrangement.cluster_model,
                    film_id=film_id,
                    attach_limit=arrangement.attach_limit,
                    max_tokens=arrangement.cluster_max_tokens,
                    dedup_days=arrangement.dedup_days,
                    release_change_window_days=arrangement.release_change_window_days,
                    story_confirm_days=arrangement.story_confirm_days,
                    run_date=day,
                    calls=calls,
                )
                await s.commit()
        except Exception:
            log.exception("%s: clustering failed for film %s", day, film_id)
            tally.cluster_films_failed += 1
        finally:
            replies.write(
                calls.results,
                day=day,
                stage="cluster",
                provider=arrangement.cluster_provider,
                model=arrangement.cluster_model,
                film_id=str(film_id),
            )


async def _link_batch(
    factory: async_sessionmaker[AsyncSession],
    client: Completer,
    arrangement: Arrangement,
    *,
    story_ids: Sequence[UUID],
    day: date,
    index: CandidateIndex,
    rule_on: bool,
    replies: Replies,
    verdicts: dict[UUID, UUID | None],
    tally: Tally,
) -> None:
    """One batch as production's link stage runs it: zero-candidate and rule rejections
    commit before the call, so a failed call takes back only the model's verdicts."""
    tally.link_batches += 1
    calls = CallLog()
    async with factory() as s:
        stories = (await s.scalars(select(Story).where(Story.id.in_(story_ids)))).all()
        batch = [
            StoryCandidates(
                story=story,
                candidates=select_candidates(
                    index,
                    headline=story.title,
                    dek=story_dek(story),
                    threshold=arrangement.threshold,
                    limit=arrangement.limit,
                ),
            )
            for story in stories
        ]
        zero = [e.story for e in batch if e.candidates.is_empty]
        to_classify = [e for e in batch if not e.candidates.is_empty]
        tally.zero_candidate += reject_zero_candidate_stories(zero)
        settled = list(zero)
        if rule_on:
            verdicts_here = [
                (e.story, decide(e.story.title, story_dek(e.story), e.candidates))
                for e in to_classify
            ]
            rejected = [(st, v) for st, v in verdicts_here if v.outcome == "reject"]
            tally.rule_rejected += apply_rule_rejections(rejected)
            skipped = {st.id for st, _ in rejected}
            settled += [st for st, _ in rejected]
            to_classify = [e for e in to_classify if e.story.id not in skipped]
        await s.commit()
        for story in settled:
            verdicts[story.id] = None
        # Read now: a failed call rolls the session back, and an expired story cannot be read
        # again outside the async context.
        asked = [(e.story.id, e.story.url) for e in to_classify]

        try:
            await link_retrieval_story_batch(
                client=client,
                model=arrangement.link_model,
                batch=to_classify,
                floor=arrangement.floor,
                run_date=day,
                calls=calls,
            )
            await s.commit()
        except Exception:
            log.exception("%s: link batch of %d stories failed", day, len(to_classify))
            tally.link_batches_failed += 1
            await s.rollback()
        else:
            for e in to_classify:
                verdicts[e.story.id] = e.story.film_id
        finally:
            replies.write(
                calls.results,
                day=day,
                stage="link",
                provider=arrangement.link_provider,
                model=arrangement.link_model,
                stories=[url for _, url in asked],
            )


# --- Published events ------------------------------------------------------------------


async def published_events(
    session: AsyncSession, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """One row per event holding at least one of the window's stories, with those stories."""
    rows = await session.execute(
        select(
            Event.id,
            Event.film_id,
            Film.tmdb_id,
            Film.title,
            Event.event_type,
            Event.confidence,
            Event.provenance,
            Event.created_at,
            Event.occurred_at,
            func.array_agg(Story.url),
        )
        .join(EventStory, EventStory.event_id == Event.id)
        .join(Story, Story.id == EventStory.story_id)
        .join(Film, Film.id == Event.film_id)
        .where(Story.fetched_at >= start, Story.fetched_at < end)
        .group_by(Event.id, Film.tmdb_id, Film.title)
        .order_by(Event.created_at, Event.id)
    )
    return [
        {
            "event_id": str(event_id),
            "film_id": str(film_id),
            "tmdb_id": tmdb_id,
            "film_title": title,
            "event_type": event_type,
            "confidence": confidence,
            "provenance": provenance,
            # Events created before the window are the ones a window story was attached to.
            "created_in_replay": created_at >= start,
            "created_at": created_at.isoformat(),
            "occurred_at": occurred_at.isoformat(),
            "story_urls": sorted(urls),
        }
        for (
            event_id,
            film_id,
            tmdb_id,
            title,
            event_type,
            confidence,
            provenance,
            created_at,
            occurred_at,
            urls,
        ) in rows.all()
    ]


# --- Entry point ----------------------------------------------------------------------


def stage_settings(settings: Settings) -> Settings:
    """Effort stays unset on every call, as NEU-3012 benchmarked it (spec § *Arrangements*)."""
    return settings.model_copy(update={"link_effort": None, "cluster_effort": None})


async def replay(args: argparse.Namespace) -> dict[str, Any]:
    arrangement = ARRANGEMENTS[args.arrangement]
    start, end = day_start(args.start), day_start(args.end)
    rates = {
        (p, m): rates_for(p, m)
        for p, m in (
            (arrangement.link_provider, arrangement.link_model),
            (arrangement.cluster_provider, arrangement.cluster_model),
        )
    }
    settings = stage_settings(get_settings())
    source = make_url(settings.database_url.get_secret_value())
    scratch = scratch_url(source)

    counts_before = await row_counts(source)
    await create_scratch(source, scratch)
    log.info("copied %s to %s", source.database, scratch.database)
    engine = create_async_engine(scratch)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    args.out.mkdir(parents=True, exist_ok=True)
    tally = Tally()
    verdicts: dict[UUID, UUID | None] = {}
    try:
        async with factory() as s:
            stored = await stored_verdicts(s, start)
            film_ingested_at = {
                film_id: created
                for film_id, created in (await s.execute(select(Film.id, Film.created_at))).all()
            }
            await rewind(s, start)
        window = [s for s in stored if s.fetched_at < end]
        started = run_starts(stored)
        rule_days = rule_reject_days(stored)
        story_days = replay_days(window, args.start, args.end - timedelta(days=1))

        overrides = {"link": arrangement.link_provider, "cluster": arrangement.cluster_provider}
        with (args.out / "replies.jsonl").open("w") as out:
            replies = Replies(out, rates)
            async with Gateway(settings, overrides=overrides) as gateway:
                for day in window_days(args.start, args.end):
                    cut = started.get(day)
                    async with factory() as s:
                        index = without_films_ingested_after(
                            await build_candidate_index(s, as_of=day, history_at=cut),
                            cut or end_of_day(day),
                            film_ingested_at,
                        )
                    rule_on = arrangement.rule_reject == "on" or (
                        arrangement.rule_reject == "as-production" and day in rule_days
                    )
                    await replay_day(
                        factory,
                        gateway,
                        arrangement,
                        day=day,
                        run_at=cut or end_of_day(day),
                        story_days=story_days,
                        index=index,
                        rule_on=rule_on,
                        replies=replies,
                        verdicts=verdicts,
                        tally=tally,
                        link_only=args.link_only,
                    )
                    log.info(
                        "%s replayed: %d link calls, %d cluster calls, $%.4f so far",
                        day,
                        replies.calls["link"],
                        replies.calls["cluster"],
                        sum(replies.cost.values()),
                    )

        async with factory() as s:
            events = await published_events(s, start, end)
        with (args.out / "events.jsonl").open("w") as out:
            for row in events:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
    finally:
        await engine.dispose()
        if not args.keep_scratch:
            await drop_scratch(source, scratch)

    check = compare_verdicts(window, verdicts)
    counts_after = await row_counts(source)
    if counts_after != counts_before:
        log.warning(
            "%s changed during the replay: %s → %s", source.database, counts_before, counts_after
        )
    summary = {
        "arrangement": asdict(arrangement),
        "window": {"from": args.start.isoformat(), "to": args.end.isoformat()},
        "hold_out": args.hold_out,
        "link_only": args.link_only,
        "stories": len(window),
        "published_events": len(events),
        "events_created_in_replay": sum(1 for e in events if e["created_in_replay"]),
        "tally": asdict(tally),
        "calls": dict(replies.calls),
        "cost_usd": {stage: round(cost, 4) for stage, cost in replies.cost.items()},
        "verdict_check": {
            "compared": check.compared,
            "matched": check.matched,
            "outcomes": dict(check.outcomes),
            "not_compared": dict(check.not_compared),
        },
        "source_row_counts": {"before": counts_before, "after": counts_after},
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def _day(raw: str) -> date:
    return date.fromisoformat(raw)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--arrangement", choices=sorted(ARRANGEMENTS), required=True)
    parser.add_argument("--from", dest="start", type=_day, required=True, help="first UTC day")
    parser.add_argument(
        "--to",
        dest="end",
        type=_day,
        default=None,
        help="the UTC day after the last; default the day after --from",
    )
    parser.add_argument(
        "--hold-out", action="store_true", help="allow a window reaching the hold-out (NEU-3038)"
    )
    parser.add_argument("--out", type=Path, default=None, help="default replays/<name>_<from>_<to>")
    parser.add_argument(
        "--link-only",
        action="store_true",
        help="skip the cluster calls: link verdicts and the sanity check only, no events",
    )
    parser.add_argument(
        "--keep-scratch", action="store_true", help="keep the scratch database for inspection"
    )
    args = parser.parse_args(argv)
    if args.end is None:
        args.end = args.start + timedelta(days=1)
    if args.out is None:
        args.out = Path("replays") / f"{args.arrangement}_{args.start}_{args.end}"
    return args


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    args = parse_args(argv)
    try:
        check_window(args.start, args.end, hold_out=args.hold_out)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    summary = asyncio.run(replay(args))
    print(json.dumps(summary, indent=2))
    print(f"wrote {args.out}/events.jsonl, replies.jsonl and summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
