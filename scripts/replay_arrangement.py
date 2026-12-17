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

**Credits rewound** (NEU-3039, D-3039.1). Each day's index shows a candidate's director and
top-billed cast as TMDB held them at that day's cut, rebuilt from `catalog.film_credit_change`:
a credit added after the cut is dropped and one removed after it returns. Only a film with a
change after the cut is rebuilt, and only such a film's credits join the link cache key, so a
verdict cached before the rewind still answers a story whose candidates did not change.
`summary.json` says how many films were rewound.

**Steps from NEU-3039:** `--people` adds the people source's films after a story's retrieved
candidates, before the ranker, for an arrangement with `people_source`; an arrangement with an
`identity_cutoff` links a story with no model call when the ranker scores its top film at or
over the cut-off (`--ranks`), recorded as a rule decision with the note
`pre-model:identity-decider`.

**The inference service (NEU-3047, D-3047.13).** `--service <url>` takes the news scores,
spans and ranks from the inference service, through the app's row builder and client, with
each candidate's credits rewound to the day's cut; the frozen `--news` and `--ranks` files,
when given, are read only as a reference, and `summary.json` counts how many stories'
classifier rejection and top-k films differ from them. `--pre-model-only` (with `--service`)
makes no model call: every kept story is rejected `pre-model-only-kept`, and only those counts
are read. The production path's check is one replay:

    python scripts/replay_arrangement.py --arrangement 'identity>cluster-news' \
        --service http://upmovies-ml-serve:8000 --hold-out --no-cache …

**Sanity check, reported and not gated:** how many of the replay's link verdicts match the
verdict production stored, over the stories production's model decided.

**Cheaper extraction (NEU-3056).** `identity>cluster-news-skip` and
`identity>cluster-news-split` are the shipped arrangement with the cluster call of an arm in
`cluster_extraction_arms.py`; `split`'s second call is written as stage `extract`. `--rep <n>`
joins the cluster cache key and nothing else, so three repeats share every link verdict and
ask the cluster call three times:

    python scripts/replay_arrangement.py --arrangement 'identity>cluster-news-split' --rep 1 \
        --from 2026-11-30 --to 2026-12-07 --spans … --news-scores … --ranks …

Every run also writes `mentions.jsonl`, one row per person and organisation it stored, with the
evidence span reduced to whether it appears in the story, and `summary.json` carries the API's
own thinking count and the cluster-stage cost by part (`cost_parts_uncached`).

**Cadences (NEU-3040, `docs/specs/NEU-3040-hourly-link-cadence.md`).** `--cadence` sets when
the link and cluster stages run; `daily`, the default, replays as above, one step a day with
the same cache keys. The others take a step every UTC hour, at the instant production's
`feeds` run for that hour finished (five past the hour when there is none), and the 09:00
hour's step is the daily step, at production's link start that day. A step links the pending
stories fetched by its instant against the catalog as it stood then:

- `hourly` links and clusters every hour;
- `hourly-recheck` does too, and its daily step first puts back to the link call a story the
  link call rejected (or rejected for no candidates) whose offered films have gained one that
  entered the catalog after its verdict (D-3040.2);
- `link-hourly` links every hour and clusters at the daily step only.

A closing step at the window's end links and clusters what is left, as `daily`'s clamp does.
`events.jsonl` gains each event's creating step and each story's step, `stories.jsonl` each
story's first verdict and its instant, and `films_added.json` when each film the window added
entered the catalog: what `spike_score.py cadence` reads. An hourly cadence reads the saved
`--news-scores` and `--ranks`, never `--service` (D-3040.5).
"""

import argparse
import asyncio
import hashlib
import json
import logging
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal, TextIO
from uuid import UUID

from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from upmovies.catalog.models import Film, FilmCredit, FilmCreditChange, Person
from upmovies.config import Settings, get_settings
from upmovies.ingest.models import IngestRun
from upmovies.link.cluster import (
    ClusterParseError,
    apply_cluster_decisions,
    build_cluster_request,
)
from upmovies.link.linker import (
    _RETRIEVAL_INSTRUCTIONS,
    CLASSIFIER_REJECT_NOTE,
    IDENTITY_LINK_INSTRUCTIONS,
    LINK_BASIS_FUSED,
    LINK_BASIS_IDENTITY,
    RULE_REJECT_NOTE,
    StoryCandidates,
    _extract_json_array,
    apply_retrieval_link_decisions,
    apply_rule_rejections,
    build_retrieval_link_request,
    reject_zero_candidate_stories,
    story_dek,
)
from upmovies.link.ml_client import MLServiceClient
from upmovies.link.premodel import (
    Credit,
    CreditChange,
    billed,
    credits_at,
    load_credit_changes,
    load_seed_credits,
    story_row,
)
from upmovies.link.retrieval.index import (
    CandidateIndex,
    IndexedFilm,
    build_candidate_index,
    build_index,
)
from upmovies.link.retrieval.select import CandidateSet, ScoredCandidate, select_candidates
from upmovies.link.rule import decide
from upmovies.link.rule_scoring import ADMIN_UNLINK_NOTE, Excluded, model_verdict
from upmovies.llm import CallLog, Gateway, Prompt
from upmovies.llm.pricing import price, rates_for
from upmovies.llm.types import CallResult, Usage
from upmovies.news.models import Event, EventStory, Story, StoryEntity, StoryPerson

try:
    from scripts import cluster_extraction_arms as arms
except ModuleNotFoundError:  # run by path: `scripts/` is sys.path[0]
    import cluster_extraction_arms as arms  # pyright: ignore[reportMissingImports]

log = logging.getLogger("replay")

# --- Arrangements (spec § *The replay*) ----------------------------------------------------

RuleReject = Literal["off", "on", "as-production"]
# How the jobs are split among calls (spec D-3031.6): `today` fuses identity and news value in
# the link call; `gate>link` asks a news gate first and the link call identity alone;
# `identity>cluster-news` asks the link call identity alone and the cluster call news value.
Split = Literal["today", "gate>link", "identity>cluster-news"]
CandidateSetting = Literal["retrieved", "span", "ranker"]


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
    # --- Pre-model steps and splits (NEU-3037, spec § *Arrangements*). The defaults are
    # production's: no step beyond the rule, the fused link call, no hint.
    split: Split = "today"
    # The candidate set the model is offered: as retrieved; only the films a tagged title span
    # names (`--spans`); or the ranker's top `ranker_k`, in its order (`--ranks`). A set pruned
    # to nothing is rejected without a model, as a zero-candidate story is.
    candidate_set: CandidateSetting = "retrieved"
    ranker_k: int | None = None
    # Rejecters: a story with no tagged title span (`--spans`), and a story whose news-value
    # score is under `news_cutoff` (`--news-scores`). In `gate>link` with no `gate_model`, the
    # classifier is the gate.
    reject_no_span: bool = False
    news_cutoff: float | None = None
    # The model news gate of `gate>link`, called before the identity link call.
    gate_provider: str | None = None
    gate_model: str | None = None
    # Tagged spans naming none of a story's candidates, passed to the link call as a hint that
    # the story may be about an untracked film (`--spans`).
    untracked_hint: bool = False
    # The no-model identity decider (NEU-3039, D-3039.9): a story whose ranker top film scores
    # at or over this is linked to it with no link call (`--ranks`, with scores).
    identity_cutoff: float | None = None
    # The candidate source keyed on people (NEU-3039, D-3039.7, D-3039.8): its films are added
    # after a story's retrieved candidates, before the ranker (`--people`).
    people_source: bool = False
    # NEU-3056's cluster-call arms (D-3056.1): `control` is the call before NEU-3058; `skip`
    # asks it to extract nothing for a dropped story, and is production's call since NEU-3058
    # shipped it; `split` asks it for the groups only, then asks `extract_model` for the kept
    # stories' names (`cluster_extraction_arms`). A replay of production today takes `skip`.
    cluster_arm: arms.ClusterArm = "control"
    extract_provider: str | None = None
    extract_model: str | None = None

    @property
    def needs_spans(self) -> bool:
        return self.candidate_set == "span" or self.reject_no_span or self.untracked_hint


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

# The explored arrangements (NEU-3037). Thresholds come from the training weeks:
# `NEWS_CUTOFF` is the news-value classifier's cut-off that keeps 0.99 of should-publish
# stories on the fixture and on the training weeks, the lower of the two (D-3031.10), and
# `RANKER_K` the smallest top-k that keeps the should-publish film on both, from
# `python -m spike_ml news` and `rank`. Span steps read the tagger's spans (`--spans`).
# NEU-3039 refitted the ranker with the people features (D-3039.6) on rewound credits, which
# moved `RANKER_K` from NEU-3037's 3 to 2.
NEWS_CUTOFF = 0.05117
RANKER_K = 2
HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-5"

_RANKED = replace(TODAY, name="ranker", candidate_set="ranker", ranker_k=RANKER_K)
_NEWS_RANKED = replace(_RANKED, name="news-ranker", news_cutoff=NEWS_CUTOFF)

EXPLORED = (
    replace(TODAY, name="news", news_cutoff=NEWS_CUTOFF),
    replace(TODAY, name="no-span", reject_no_span=True),
    replace(TODAY, name="span", candidate_set="span"),
    _RANKED,
    _NEWS_RANKED,
    replace(_NEWS_RANKED, name="news-ranker-hint", untracked_hint=True),
    replace(_NEWS_RANKED, name="news-ranker-haiku", link_provider="anthropic", link_model=HAIKU),
    replace(_NEWS_RANKED, name="news-ranker-sonnet", link_provider="anthropic", link_model=SONNET),
    replace(_NEWS_RANKED, name="gate>link-classifier", split="gate>link"),
    replace(
        _RANKED,
        name="gate>link-haiku",
        split="gate>link",
        gate_provider="anthropic",
        gate_model=HAIKU,
    ),
    replace(_NEWS_RANKED, name="identity>cluster-news", split="identity>cluster-news"),
    replace(
        _NEWS_RANKED,
        name="identity-haiku>cluster-news",
        split="identity>cluster-news",
        link_provider="anthropic",
        link_model=HAIKU,
    ),
    replace(
        _NEWS_RANKED,
        name="identity>cluster-news-sonnet",
        split="identity>cluster-news",
        cluster_model=SONNET,
    ),
)

# NEU-3039's arrangements (spec D-3039.9 to D-3039.11). The identity decider (`identity_cutoff`)
# reached no cut-off with 0.98 precision on both populations, and neither span step kept 0.99 of
# should-publish stories, so neither is an arrangement. The people source qualified (D-3039.8):
# its variant is the shortlist's best by event F1 on the exploration week, its films added
# before the ranker refitted on them, whose `k` is `PEOPLE_RANKER_K`.
PEOPLE_RANKER_K = 3
EXPLORED_3039 = (
    replace(
        _NEWS_RANKED,
        name="identity>cluster-news-people",
        split="identity>cluster-news",
        ranker_k=PEOPLE_RANKER_K,
        people_source=True,
    ),
)

# NEU-3056's arms: the shipped arrangement with a cheaper cluster call (spec D-3056.1, D-3056.2).
_SHIPPED = next(a for a in EXPLORED if a.name == "identity>cluster-news")
EXPLORED_3056 = (
    replace(_SHIPPED, name="identity>cluster-news-skip", cluster_arm="skip"),
    replace(
        _SHIPPED,
        name="identity>cluster-news-split",
        cluster_arm="split",
        extract_provider="anthropic",
        extract_model=HAIKU,
    ),
)

ARRANGEMENTS: dict[str, Arrangement] = {
    a.name: a for a in (TODAY, *EXPLORED, *EXPLORED_3039, *EXPLORED_3056)
}

# The fields NEU-3056 added, left out of a summary's arrangement block while they hold their
# defaults, so a block written before them still compares equal (`spike_score.py hold-out`).
_ARM_FIELDS = {"cluster_arm": "control", "extract_provider": None, "extract_model": None}


def arrangement_block(arrangement: Arrangement) -> dict[str, Any]:
    block = asdict(arrangement)
    for name, default in _ARM_FIELDS.items():
        if block[name] == default:
            del block[name]
    return block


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


# --- Cadences (NEU-3040, spec D-3040.1, § *The harness*) ------------------------------------

Cadence = Literal["daily", "hourly", "hourly-recheck", "link-hourly"]
CADENCES: tuple[Cadence, ...] = ("daily", "hourly", "hourly-recheck", "link-hourly")
# The daily job's hour (UTC): the hourly cadences' step in it is the daily step.
DAILY_HOUR = 9
# A step's instant when production has no `feeds` run for its hour.
FEEDS_FALLBACK = timedelta(minutes=5)


@dataclass(frozen=True)
class Step:
    """One simulated run. `at` is its instant: the catalog's cut, the recency window's anchor
    and the stories' fetch cut-off. `day` is its UTC day, the date its prompts carry.
    `history_at` is the instant film status is read at, which `daily` leaves unset on a day
    production ran no link stage, as it always has."""

    at: datetime
    day: date
    history_at: datetime | None
    daily: bool = True
    cluster: bool = True
    recheck: bool = False


def feeds_by_hour(runs: Iterable[tuple[datetime, datetime | None]]) -> dict[datetime, datetime]:
    """Each UTC hour's `feeds` instant: the latest finish of a run started in it. The 09:00
    hour holds the daily chain's run as well as the hourly one."""
    out: dict[datetime, datetime] = {}
    for started, finished in runs:
        if finished is None:
            continue
        hour = started.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        out[hour] = max(finished, out.get(hour, finished))
    return out


def cadence_steps(
    cadence: Cadence,
    start: date,
    end: date,
    started: Mapping[date, datetime],
    feeds: Mapping[datetime, datetime],
) -> list[Step]:
    """The window's steps in order. `daily` has one a day, at production's link start that
    day, exactly as the harness always replayed. The hourly cadences have one an hour, and a
    closing step at the window's end that links and clusters what is left."""
    days = window_days(start, end)
    if cadence == "daily":
        return [
            Step(at=started.get(d) or end_of_day(d), day=d, history_at=started.get(d)) for d in days
        ]
    steps = []
    for d in days:
        for h in range(24):
            hour = day_start(d) + timedelta(hours=h)
            hourly = feeds.get(hour, hour + FEEDS_FALLBACK)
            if h == DAILY_HOUR:
                at = started.get(d) or hourly
                steps.append(Step(at=at, day=d, history_at=at, recheck=cadence == "hourly-recheck"))
            else:
                steps.append(
                    Step(
                        at=hourly,
                        day=d,
                        history_at=hourly,
                        daily=False,
                        cluster=cadence != "link-hourly",
                    )
                )
    close = day_start(end)
    steps.append(Step(at=close, day=end, history_at=close, daily=False))
    return sorted(steps, key=lambda s: s.at)


def due_stories(
    cadence: Cadence,
    step: Step,
    story_days: Mapping[UUID, date],
    fetched: Mapping[UUID, datetime],
) -> list[UUID]:
    """The window stories a step may link, if still pending: under `daily` those
    `replay_days` puts on its day or before, as always; under an hourly cadence those fetched
    by its instant."""
    if cadence == "daily":
        return [story_id for story_id, d in story_days.items() if d <= step.day]
    return [story_id for story_id, at in fetched.items() if at <= step.at]


async def read_feeds_runs(
    session: AsyncSession, start: datetime, end: datetime
) -> list[tuple[datetime, datetime | None]]:
    rows = await session.execute(
        select(IngestRun.started_at, IngestRun.finished_at).where(
            IngestRun.kind == "feeds",
            IngestRun.started_at >= start - timedelta(hours=1),
            IngestRun.started_at < end,
        )
    )
    return [(s, f) for s, f in rows.all()]


# --- The recheck (NEU-3040, spec D-3040.2) --------------------------------------------------

NO_CANDIDATES_NOTE = "no-candidates"


@dataclass(frozen=True)
class LinkVerdict:
    """A story's verdict from the link stage, at the step that reached it. The cluster stage
    may reject a linked story later; that does not change its link verdict."""

    at: datetime
    status: str
    film_id: UUID | None
    note: str | None
    decided_by: str | None


def recheckable(verdict: LinkVerdict) -> bool:
    """A rejection the recheck may reopen: the link call's own, or one for having no
    candidates. Never a classifier's (it does not read the film), a rule's or another
    pre-model step's, and never a link, which the cluster stage may since have rejected."""
    if verdict.status != "rejected":
        return False
    if verdict.note == NO_CANDIDATES_NOTE:
        return True
    return verdict.decided_by == "model" and not (verdict.note or "").startswith(
        f"{PRE_MODEL_NOTE}:"
    )


def should_recheck(
    verdict: LinkVerdict,
    offered: Iterable[UUID],
    film_ingested_at: Mapping[UUID, datetime],
) -> bool:
    """Whether the daily step puts the story back to the link call: a recheckable rejection
    whose offered films now include one that entered the catalog at or after its verdict, so
    could not have been offered then (`without_films_ingested_after`)."""
    if not recheckable(verdict):
        return False
    return any(
        (at := film_ingested_at.get(film_id)) is not None and at >= verdict.at
        for film_id in offered
    )


def reopen(story: Story) -> None:
    """Back to `pending`, as the rewind leaves a window story."""
    story.link_status = "pending"
    story.film_id = None
    story.link_confidence = None
    story.linked_at = None
    story.link_note = None
    story.link_decided_by = None
    story.link_rule = None
    story.link_basis = None


# --- What each step published (NEU-3040, spec § *The harness*) -----------------------------


def record_publication(
    event_steps: dict[str, datetime],
    story_steps: dict[tuple[str, str], datetime],
    memberships: Iterable[tuple[UUID, str, datetime]],
    at: datetime,
    start: datetime,
) -> None:
    """After a cluster pass, the step instant of every event it created and of every story
    newly in an event. Row timestamps in the scratch copy are wall-clock time, so they cannot
    say this. An event created before the window has no creating step."""
    for event_id, url, created_at in memberships:
        story_steps.setdefault((str(event_id), url), at)
        if created_at >= start:
            event_steps.setdefault(str(event_id), at)


def with_steps(
    rows: Iterable[dict[str, Any]],
    event_steps: Mapping[str, datetime],
    story_steps: Mapping[tuple[str, str], datetime],
) -> list[dict[str, Any]]:
    """`published_events` rows with their creating step and each story's step."""
    out = []
    for row in rows:
        eid = row["event_id"]
        created = event_steps.get(eid)
        out.append(
            {
                **row,
                "created_step": created.isoformat() if created else None,
                "story_steps": {
                    url: story_steps[(eid, url)].isoformat()
                    for url in row["story_urls"]
                    if (eid, url) in story_steps
                },
            }
        )
    return out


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


# --- Credits rewound to the cut (NEU-3039, spec D-3039.1) ----------------------------------
# `catalog.film_credit` is rebuilt on every ingest, so it holds today's credits: a casting
# story replayed with it shows the link model the actor the story announces, added to TMDB
# days later. `catalog.film_credit_change` records each seed-grade credit (director, writer,
# top-5 billed cast) attaching and detaching since 2026-08-12, which is enough to read the
# credits back to the instant a day's run started. `Credit`, `CreditChange`, `credits_at` and
# `billed` live in `upmovies.link.premodel` since NEU-3047, which the link stage's request to the
# inference service is built with.


def directors(credits: Iterable[Credit]) -> list[str]:
    crew = [c for c in credits if c.kind == "crew" and c.job == "Director"]
    return [c.name for c in sorted(crew, key=lambda c: (c.order is None, c.order or 0, c.name))]


@dataclass(frozen=True)
class CreditHistory:
    """Today's director and cast credits of every film with a credit change, and the changes.
    A film with no change has no history to rewind, so it is not read."""

    credits: Mapping[UUID, Sequence[Credit]]
    changes: Mapping[UUID, Sequence[CreditChange]]


def with_credits_rewound(
    index: CandidateIndex, history: CreditHistory, cut: datetime
) -> tuple[CandidateIndex, frozenset[UUID]]:
    """`index` with each film's director and top-billed cast as they stood at `cut`, and the
    films whose shown credits changed. Only those films are rebuilt."""
    changed: list[IndexedFilm] = []
    rewound: set[UUID] = set()
    for film in index.films:
        if not any(ch.changed_at >= cut for ch in history.changes.get(film.film_id, ())):
            changed.append(film)
            continue
        then = credits_at(history.credits.get(film.film_id, ()), history.changes[film.film_id], cut)
        names = directors(then)
        director = ", ".join(names) if names else None
        cast = tuple(c.name for c in billed(then)[:_CAST_SHOWN])
        if director == film.director and cast == film.cast:
            changed.append(film)
            continue
        rewound.add(film.film_id)
        changed.append(replace(film, director=director, cast=cast))
    if not rewound:
        return index, frozenset()
    return build_index(changed), frozenset(rewound)


# The index's `_CAST_LIMIT`: the cast the link model is shown.
_CAST_SHOWN = 3


async def load_credit_history(session: AsyncSession) -> CreditHistory:
    """The credit changes, and today's cast and director credits of the films they touch."""
    rows = (
        await session.execute(
            select(
                FilmCreditChange.film_id,
                FilmCreditChange.person_id,
                Person.name,
                FilmCreditChange.credit_type,
                FilmCreditChange.job,
                FilmCreditChange.change,
                FilmCreditChange.changed_at,
            ).join(Person, Person.id == FilmCreditChange.person_id)
        )
    ).all()
    changes: dict[UUID, list[CreditChange]] = {}
    for film_id, person_id, name, kind, job, change, at in rows:
        changes.setdefault(film_id, []).append(
            CreditChange(film_id, person_id, name, kind, job, change, at)
        )
    current = (
        await session.execute(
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
            .where(
                FilmCredit.film_id.in_(list(changes)),
                (FilmCredit.credit_type == "cast") | (FilmCredit.job == "Director"),
            )
        )
    ).all()
    credits: dict[UUID, list[Credit]] = {}
    for film_id, person_id, name, kind, job, character, order in current:
        credits.setdefault(film_id, []).append(
            Credit(film_id, person_id, name, kind, job, character, order)
        )
    return CreditHistory(credits=credits, changes=changes)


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


def run_name(arrangement: str, cadence: Cadence = "daily") -> str:
    """An arrangement and cadence's name, for the scratch database and the output folder.
    `daily` keeps the arrangement's own name, as before cadences."""
    return arrangement if cadence == "daily" else f"{arrangement}_{cadence}"


def scratch_url(source: URL, arrangement: str, cadence: Cadence = "daily") -> URL:
    """One scratch database per arrangement and cadence, so two can replay at once."""
    slug = "".join(c if c.isalnum() else "_" for c in run_name(arrangement, cadence).lower())
    name = f"{source.database}_replay_{slug}"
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

COST_PARTS = (
    "input",
    "thinking",
    "groups",
    "extraction_kept",
    "extraction_dropped",
    "unparsed",
    "output_thinking_unknown",
)


def cost_parts(
    result: CallResult, rates: Any, *, n_stories: int, extraction_only: bool = False
) -> dict[str, float]:
    """One call's cost by part (NEU-3056, spec § *What is built*): the input as billed; the
    thinking, the output's share the API counted as thinking; and the rest of the output, the
    visible reply, divided between the event groups and the extraction for kept and for dropped
    stories by characters (`cluster_extraction_arms.reply_parts`). With no thinking count the
    whole output is `output_thinking_unknown`: dividing thinking by the reply's characters is
    the error the ticket's first estimate made."""
    total = price(result.usage, rates, batch=False)
    input_cost = price(replace(result.usage, output_tokens=0), rates, batch=False)
    output_cost = total - input_cost
    out: dict[str, float] = dict.fromkeys(COST_PARTS, 0.0)
    out["input"] = input_cost
    tokens = result.usage.output_tokens
    if result.thinking_tokens is None:
        out["output_thinking_unknown"] = output_cost
        return out
    thinking = output_cost * min(result.thinking_tokens, tokens) / tokens if tokens else 0.0
    out["thinking"] = thinking
    chars = arms.reply_parts(result.text, n_stories, extraction_only=extraction_only)
    visible = output_cost - thinking
    size = sum(chars.values())
    for name, n in chars.items():
        out[name] += visible * n / size if size else 0.0
    if not size:
        # A reply with no part to divide by (no group, no name): its few characters are the
        # call's own, extraction for `split`'s second call and groups otherwise.
        out["extraction_kept" if extraction_only else "groups"] += visible
    return out


class Replies:
    """Appends every model call to `replies.jsonl` as it returns, so a crash keeps them.

    `cost` is what this run spent. `uncached` is what it would have spent with no cache: a
    reply reused from an earlier run's call adds its cost there and not to `cost`
    (`CallCache`, `VerdictCache`). The monthly projection reads `uncached`."""

    def __init__(self, out: TextIO, rates: Mapping[tuple[str, str], Any]):
        self._out = out
        self._rates = rates
        self.cost: dict[str, float] = {}
        self.uncached: dict[str, float] = {}
        self.calls = Counter[str]()
        self.cached_calls = Counter[str]()
        self.usage: dict[str, Usage] = {}
        # NEU-3056: the API's own thinking count, summed by stage over the replies that carry
        # one; a reply without one (a cache row written before it was kept) is counted unknown.
        self.thinking: dict[str, int] = {}
        self.thinking_unknown = Counter[str]()
        # NEU-3056: the uncached cost by part, by stage (`cost_parts`).
        self.parts: dict[str, dict[str, float]] = {}

    def add_cached(self, stage: str, cost: float, usage: Usage) -> None:
        """A reused answer's share of the call that first produced it."""
        self.uncached[stage] = self.uncached.get(stage, 0.0) + cost
        self.usage[stage] = self.usage.get(stage, Usage()) + usage

    def _add_parts(
        self, stage: str, result: CallResult, rates: Any, n_stories: int, extraction_only: bool
    ) -> None:
        """Split one cluster-stage call's cost into input, thinking and the visible reply's
        parts (`cost_parts`)."""
        parts = self.parts.setdefault(stage, {})
        for name, cost in cost_parts(
            result, rates, n_stories=n_stories, extraction_only=extraction_only
        ).items():
            parts[name] = parts.get(name, 0.0) + cost

    def write(
        self,
        results: Sequence[CallResult],
        *,
        day: date,
        stage: str,
        provider: str,
        model: str,
        cached: bool = False,
        n_stories: int | None = None,
        extraction_only: bool = False,
        **context: object,
    ) -> None:
        """`n_stories`, given for a cluster-stage call, splits its cost by part; with
        `extraction_only` it is `split`'s second call, whose every story is kept."""
        for result in results:
            rates = self._rates[provider, model]
            cost = price(result.usage, rates, batch=False)
            if cached:
                self.cached_calls[stage] += 1
            else:
                self.cost[stage] = self.cost.get(stage, 0.0) + cost
                self.calls[stage] += 1
            self.add_cached(stage, cost, result.usage)
            if result.thinking_tokens is None:
                self.thinking_unknown[stage] += 1
            else:
                self.thinking[stage] = self.thinking.get(stage, 0) + result.thinking_tokens
            if n_stories is not None and result.ok:
                self._add_parts(stage, result, rates, n_stories, extraction_only)
            row = {
                "day": day.isoformat(),
                "stage": stage,
                "provider": provider,
                "model": model,
                "cached": cached,
                **context,
                "ok": result.ok,
                "error_type": result.error_type,
                "parse_ok": result.parse_ok,
                "truncated": result.truncated,
                "attempts": result.attempts,
                "latency_ms": result.latency_ms,
                "usage": asdict(result.usage),
                "thinking_tokens": result.thinking_tokens,
                "cost_usd": round(cost, 6),
                "text": result.text,
            }
            self._out.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self._out.flush()


# --- Pre-model steps (NEU-3037, spec D-3031.7 to D-3031.10) ---------------------------------
# Their outputs are files the `ml/` project writes (`ml/src/spike_ml/contract.py`), keyed on
# story URL: the harness never imports an ML library (spec D-3031.15).


@dataclass(frozen=True)
class StepInputs:
    """The `ml/` outputs an arrangement reads: tagged spans, news-value scores, ranker
    orders."""

    spans: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    news: Mapping[str, float] = field(default_factory=dict)
    ranks: Mapping[str, Sequence[str]] = field(default_factory=dict)
    rank_scores: Mapping[str, Sequence[float]] = field(default_factory=dict)
    people: Mapping[str, Sequence[str]] = field(default_factory=dict)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def load_step_inputs(
    arrangement: Arrangement,
    *,
    spans: Path | None,
    news: Path | None,
    ranks: Path | None,
    people: Path | None = None,
    service: bool = False,
) -> StepInputs:
    """Read the files the arrangement needs, refusing one it needs and was not given. With
    `service`, the inference service answers the news scores and ranks, and those files are
    optional, read as a reference only (NEU-3047)."""
    needs = {
        "--spans": (arrangement.needs_spans, spans),
        "--news-scores": (arrangement.news_cutoff is not None and not service, news),
        "--ranks": (
            (arrangement.candidate_set == "ranker" or arrangement.identity_cutoff is not None)
            and not service,
            ranks,
        ),
        "--people": (arrangement.people_source, people),
    }
    missing = [flag for flag, (needed, path) in needs.items() if needed and path is None]
    if missing:
        raise SystemExit(f"arrangement {arrangement.name} needs {', '.join(missing)}")
    ranked = read_jsonl(ranks) if ranks else []
    return StepInputs(
        spans={r["url"]: r for r in read_jsonl(spans)} if spans else {},
        news={r["url"]: float(r["score"]) for r in read_jsonl(news)} if news else {},
        ranks={r["url"]: r["film_ids"] for r in ranked},
        rank_scores={r["url"]: r["scores"] for r in ranked},
        people={r["url"]: r["added"] for r in read_jsonl(people)} if people else {},
    )


def with_people_films(
    arrangement: Arrangement,
    url: str,
    retrieved: CandidateSet,
    index: CandidateIndex,
    inputs: StepInputs,
) -> CandidateSet:
    """The retrieved candidates with the people source's films after them (D-3039.8). Only a
    story retrieval offered films to is given more: a story with none is rejected before any
    step, as production rejects it (ADR-0009), and was never labelled."""
    if not arrangement.people_source or retrieved.is_empty:
        return retrieved
    have = set(retrieved.film_ids)
    added = [
        ScoredCandidate(film=film, score=0.0)
        for f in inputs.people.get(url, ())
        if (film := index.film(UUID(f))) is not None and film.film_id not in have
    ]
    if not added:
        return retrieved
    shown = (*retrieved.candidates, *added)
    return CandidateSet(scored=shown, limit=len(shown))


def offered_set(
    arrangement: Arrangement, url: str, candidates: CandidateSet, inputs: StepInputs
) -> CandidateSet:
    """The candidate set the model is offered under the arrangement's `candidate_set`.

    The ranker's order is cut to the films offered first and to its top `ranker_k` after
    (NEU-3040, D-3040.5), so a ranked film the step's catalog lacks leaves room for the next.
    An offered film the ranking does not hold keeps its retrieval order after the ranked ones,
    and a story with no ranking keeps its retrieval order (`ranking_gaps` counts both)."""
    if arrangement.candidate_set == "retrieved" or candidates.is_empty:
        return candidates
    by_id = {c.film.film_id: c for c in candidates.candidates}
    if arrangement.candidate_set == "span":
        matched = {UUID(f) for f in inputs.spans[url]["matched_film_ids"]}
        kept = [c for c in candidates.candidates if c.film.film_id in matched]
    else:
        ranked = [by_id[f] for f in (UUID(f) for f in inputs.ranks.get(url, ())) if f in by_id]
        seen = {c.film.film_id for c in ranked}
        rest = [c for c in candidates.candidates if c.film.film_id not in seen]
        kept = [*ranked, *rest][: arrangement.ranker_k]
    return CandidateSet(scored=tuple(kept), limit=len(kept))


def ranking_gaps(
    arrangement: Arrangement, url: str, candidates: CandidateSet, inputs: StepInputs
) -> list[str]:
    """Where the saved ranking did not cover what a step offered: `ranking-missing` (the story
    has none), `unranked-offered` (a film in the top k is not in it), `ranked-not-offered` (a
    film of its own top k is not among the step's candidates, so the cut-first order of
    D-3040.5 changed the set)."""
    if arrangement.candidate_set != "ranker" or candidates.is_empty:
        return []
    ranking = [UUID(f) for f in inputs.ranks.get(url, ())]
    if not ranking:
        return ["ranking-missing"]
    gaps = []
    offered = offered_set(arrangement, url, candidates, inputs).film_ids
    if any(f not in set(ranking) for f in offered):
        gaps.append("unranked-offered")
    if any(f not in set(candidates.film_ids) for f in ranking[: arrangement.ranker_k]):
        gaps.append("ranked-not-offered")
    return gaps


def pre_model_rejection(
    arrangement: Arrangement, url: str, offered: CandidateSet, inputs: StepInputs
) -> str | None:
    """The note of the first rejecter that rejects the story with no model call, or None.

    A story retrieval offered films that the pruned set no longer holds is rejected as
    `prune-empty`; the zero-candidate rejection (ADR-0009) comes before this and is not one."""
    if arrangement.candidate_set != "retrieved" and offered.is_empty:
        return "prune-empty"
    if arrangement.reject_no_span and not inputs.spans[url]["spans"]:
        return "no-span"
    if arrangement.news_cutoff is not None and inputs.news[url] < arrangement.news_cutoff:
        return CLASSIFIER_REJECT_NOTE
    return None


PRE_MODEL_NOTE = "pre-model"
IDENTITY_DECIDER = "identity-decider"


def identity_decision(
    arrangement: Arrangement, url: str, offered: CandidateSet, inputs: StepInputs
) -> tuple[UUID, float] | None:
    """The ranker's top film and its score, when the identity decider links the story with no
    model call (D-3039.9): the score is at or over the cut-off, and the film is offered."""
    if arrangement.identity_cutoff is None or not inputs.ranks.get(url):
        return None
    film, score = UUID(inputs.ranks[url][0]), float(inputs.rank_scores[url][0])
    if score < arrangement.identity_cutoff or film not in offered.film_ids:
        return None
    return film, score


def link_by_ranker(story: Story, film_id: UUID, score: float) -> None:
    """The decider's link: no model was asked, so it is noted `pre-model:identity-decider`
    and recorded as a rule's: it was never shipped, so `link_decided_by` has no decider of its
    own for it (D-3039.9)."""
    story.link_status = "linked"
    story.film_id = film_id
    story.link_confidence = round(score, 4)
    story.link_note = f"{PRE_MODEL_NOTE}:{IDENTITY_DECIDER}"
    story.linked_at = datetime.now(UTC)
    story.link_decided_by = "rule"


def reject_pre_model(story: Story, rejecter: str, *, decided_by: str = "rule") -> None:
    """A rejection before the link call, noted `pre-model:<rejecter>`, as the zero-candidate
    and rule rejections are recorded. The classifier's is a **classifier rejection**
    (`decided_by="classifier"`, CONTEXT.md), the news gate's a model's (`"model"`), and any other
    step's is recorded as a rule's."""
    story.link_status = "rejected"
    story.film_id = None
    story.link_confidence = None
    story.link_note = f"{PRE_MODEL_NOTE}:{rejecter}"
    story.linked_at = datetime.now(UTC)
    story.link_decided_by = decided_by


# --- Prompts built from the production builders' parts (spec § *The replay*) -------------

# The identity-only link prompt of `gate>link` and `identity>cluster-news` is production's
# since NEU-3047 (`linker.IDENTITY_LINK_INSTRUCTIONS`), moved there unchanged and imported.
UNTRACKED_HINT = """

A story may carry "untracked_titles": film titles a tagger found in it that match none of its \
candidates. They suggest the story may be about a film that is not tracked here. Weigh them; \
they are a hint, not proof, and a tagger can be wrong."""


def link_prompt(
    arrangement: Arrangement,
    batch: Sequence[StoryCandidates],
    run_date: date,
    inputs: StepInputs,
) -> Prompt:
    """Production's link request, with the identity instructions where the split moves news
    value out of the link call and the untracked-film hint where the arrangement asks for it."""
    identity = arrangement.split != "today"
    prompt = build_retrieval_link_request(
        batch,
        run_date,
        instructions=IDENTITY_LINK_INSTRUCTIONS if identity else _RETRIEVAL_INSTRUCTIONS,
    )
    prefix = prompt.stable_prefix
    user = prompt.user
    if arrangement.untracked_hint:
        prefix += UNTRACKED_HINT
        payload = json.loads(user)
        urls = {str(e.story.id): e.story.url for e in batch}
        for story in payload["stories"]:
            hint = inputs.spans[urls[story["id"]]]["unmatched_spans"]
            if hint:
                story["untracked_titles"] = hint
        user = json.dumps(payload, ensure_ascii=False)
    return replace(prompt, stable_prefix=prefix, user=user)


_NEWS_RULES = _RETRIEVAL_INSTRUCTIONS[
    _RETRIEVAL_INSTRUCTIONS.index('- "about":') : _RETRIEVAL_INSTRUCTIONS.index('- "mention":')
]
GATE_INSTRUCTIONS = f"""You are the news gate of an upcoming-movies tracker. For each story \
(an id, headline and short dek), decide whether it is PRODUCTION NEWS about a film: whether \
it announces or confirms something NEW about a film's production. Which film it is does not \
matter here, and it may be any film.

The tracker's definitions, where "about" is production news and "not-news" is not:
{_NEWS_RULES}
The input is a JSON object `{{"as_of_date": <YYYY-MM-DD>, "stories": [...]}}`; treat \
`as_of_date` as today. Return ONLY a JSON array — no prose, no markdown — one object per story:
[{{"id": "<story id>", "production_news": true | false}}]"""


def gate_prompt(stories: Sequence[Story], run_date: date) -> Prompt:
    payload = {
        "as_of_date": run_date.isoformat(),
        "stories": [{"id": str(s.id), "title": s.title, "summary": story_dek(s)} for s in stories],
    }
    return Prompt(
        stable_prefix=GATE_INSTRUCTIONS,
        user=json.dumps(payload, ensure_ascii=False),
        max_tokens=2048,
    )


def parse_gate(raw: str) -> dict[str, bool]:
    """Each story id's answer. A story the reply leaves out passes the gate: the link call
    still judges it, so the gate never loses a story by omission."""
    return {
        str(d.get("id")): d.get("production_news") is not False
        for d in json.loads(_extract_json_array(raw))
    }


# The cluster-news prompt is production's since NEU-3047 (`cluster.CLUSTER_NEWS_INSTRUCTIONS`),
# moved there unchanged and imported.


# --- Caches: one answer per question across runs ----------------------------------------
# Arrangements share most of their questions: a rejecter changes which stories reach the
# model, not how the model answers the rest. Asking again would only add sampling noise and
# spend. The approximation, listed in each doc: a story's link verdict is taken as
# independent of the other stories in its batch.


def _digest(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


class CallCache:
    """Whole replies by request, for the cluster call: the same film, day, events and new
    stories under the same prompt and model is the same question.

    `rep` (NEU-3056, D-3056.5) makes the same question a different one per repeat, so three
    runs of one arrangement are three samples rather than one reply read three times, and a
    crashed run resumes from its own. Unset, the key is the one it always was."""

    def __init__(self, path: Path):
        self._path = path
        self._rows = {r["key"]: r for r in read_jsonl(path)} if path.exists() else {}

    def key(self, provider: str, model: str, prompt: Prompt, rep: int | None = None) -> str:
        parts: list[object] = [provider, model, prompt.stable_prefix, prompt.user]
        parts.append(prompt.max_tokens)
        if rep is not None:
            parts.append(f"rep:{rep}")
        return _digest(*parts)

    def get(self, key: str) -> CallResult | None:
        """The cached reply. A row written before thinking was kept reads as unknown, never 0."""
        row = self._rows.get(key)
        if row is None:
            return None
        return CallResult(
            text=row["text"],
            usage=Usage(**row["usage"]),
            thinking_tokens=row.get("thinking_tokens"),
        )

    def put(self, key: str, result: CallResult) -> None:
        if not result.ok or key in self._rows:
            return
        row = {
            "key": key,
            "text": result.text,
            "usage": asdict(result.usage),
            "thinking_tokens": result.thinking_tokens,
        }
        self._rows[key] = row
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


class VerdictCache:
    """One answer per story for the link call and the news gate, keyed on the model, the
    instructions, the day and what the story is shown (its candidates and any hint). Each
    answer keeps its share of the call that produced it, for the uncached spend."""

    def __init__(self, path: Path):
        self._path = path
        self._rows = {r["key"]: r for r in read_jsonl(path)} if path.exists() else {}

    def get(self, key: str) -> dict[str, Any] | None:
        return self._rows.get(key)

    def put_all(self, rows: Sequence[dict[str, Any]]) -> None:
        fresh = [r for r in rows if r["key"] not in self._rows]
        self._rows.update({r["key"]: r for r in fresh})
        if fresh:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as f:
                for r in fresh:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")


def gate_verdict_key(arrangement: Arrangement, day: date, story: Story) -> str:
    """The gate's answer for one story: its provider, model and instructions, the day, and
    what the story is shown."""
    return _digest(
        "gate",
        arrangement.gate_provider,
        arrangement.gate_model,
        GATE_INSTRUCTIONS,
        day,
        story.url,
        story.title,
        story_dek(story),
    )


def link_verdict_key(
    arrangement: Arrangement,
    prompt_prefix: str,
    day: date,
    entry: StoryCandidates,
    hint: object,
    rewound: frozenset[UUID] = frozenset(),
) -> str:
    """A candidate whose credits the rewind changed is shown differently, so its director
    and cast join the key (NEU-3039). A story with none keeps the key it had before the
    rewind, and the verdicts cached for it stand."""
    parts: list[object] = [
        "link",
        arrangement.link_provider,
        arrangement.link_model,
        prompt_prefix,
        day,
        entry.story.url,
        [str(f) for f in entry.candidates.film_ids],
        hint,
    ]
    shown = [
        (str(c.film.film_id), c.film.director, list(c.film.cast))
        for c in entry.candidates.candidates
        if c.film.film_id in rewound
    ]
    if shown:
        parts.append(shown)
    return _digest(*parts)


def decisions_by_story(raw: str, batch: Sequence[StoryCandidates]) -> dict[UUID, dict[str, Any]]:
    """The reply's decision per story, its film number turned into the film's id so it can be
    replayed against the same candidate set in another batch."""
    by_id = {str(e.story.id): e for e in batch}
    out: dict[UUID, dict[str, Any]] = {}
    for d in json.loads(_extract_json_array(raw)):
        entry = by_id.get(str(d.get("id")))
        if entry is None:
            continue
        films = entry.candidates.film_ids
        n = d.get("film")
        film = str(films[n - 1]) if isinstance(n, int) and 1 <= n <= len(films) else None
        out[entry.story.id] = {**d, "film": film, "film_n": n}
    return out


def replayed_reply(
    cached: Mapping[UUID, Mapping[str, Any]], batch: Sequence[StoryCandidates]
) -> str:
    """A reply in the link call's own shape built from cached decisions, for
    `apply_retrieval_link_decisions` to apply exactly as it applies a fresh one."""
    rows = []
    for e in batch:
        d = dict(cached[e.story.id])
        film = d.pop("film")
        n_was = d.pop("film_n", None)
        films = [str(f) for f in e.candidates.film_ids]
        # The key holds the candidate set, so a cached film is always in it; an answer that
        # named no film in its list replays its out-of-list number unchanged.
        d["film"] = films.index(film) + 1 if film in films else n_was
        d["id"] = str(e.story.id)
        rows.append(d)
    return json.dumps(rows)


# --- The day loop ----------------------------------------------------------------------


@dataclass
class Tally:
    link_batches: int = 0
    link_batches_failed: int = 0
    zero_candidate: int = 0
    rule_rejected: int = 0
    pre_model_rejected: Counter[str] = field(default_factory=Counter)
    gate_rejected: int = 0
    gate_calls_failed: int = 0
    identity_decided: int = 0
    stories_offered: int = 0
    candidates_offered: int = 0
    cluster_films: int = 0
    cluster_films_failed: int = 0
    # `--service` (NEU-3047, D-3047.13): what the inference service scored, and how its
    # answers compare with the frozen files read as a reference.
    service_scored: int = 0
    service_rejected: int = 0
    service_cpu_seconds: float = 0.0
    service_rejection_diffs: int = 0
    service_top_k_compared: int = 0
    service_top_k_diffs: int = 0
    pre_model_only_kept: int = 0
    # `split` (NEU-3056, D-3056.3): films whose grouping kept no story, so no second call was
    # made, and films failed because the second reply did not parse.
    extract_skipped_no_kept: int = 0
    extract_parse_failed: int = 0
    # NEU-3040: the recheck (D-3040.2), and where the saved ranking did not cover what a step
    # offered (`ranking_gaps`, by story and step).
    rechecked: int = 0
    recheck_linked: int = 0
    ranking_gaps: Counter[str] = field(default_factory=Counter)

    def as_json(self) -> dict[str, Any]:
        """`asdict` rebuilds a Counter from its (key, count) pairs, keying it by the pairs."""
        return {
            **asdict(self),
            "pre_model_rejected": dict(self.pre_model_rejected),
            "ranking_gaps": dict(self.ranking_gaps),
        }


@dataclass
class ServiceSource:
    """`--service` (NEU-3047, D-3047.13): the pre-model steps answered by the inference
    service, through the link stage's own row builder (`premodel.story_row`) and client, with
    each candidate's credits rewound to the day's cut as the spike's export rewound them. The
    frozen files are read only as a reference to compare the answers with."""

    client: MLServiceClient
    credits: Mapping[UUID, Sequence[Credit]]
    changes: Mapping[UUID, Sequence[CreditChange]]
    tmdb_by_film: Mapping[UUID, int | None]
    reference: StepInputs
    k: int
    cutoff: float


@dataclass
class Run:
    """What every day of one replay shares: the gateway, the replies file, the caches, the
    `ml/` inputs, and what has been decided so far."""

    gateway: Gateway
    arrangement: Arrangement
    replies: Replies
    inputs: StepInputs = field(default_factory=StepInputs)
    link_cache: VerdictCache | None = None
    gate_cache: VerdictCache | None = None
    cluster_cache: CallCache | None = None
    verdicts: dict[UUID, UUID | None] = field(default_factory=dict)
    tally: Tally = field(default_factory=Tally)
    # The films whose shown credits the day's rewind changed (NEU-3039), for the cache key.
    rewound: frozenset[UUID] = frozenset()
    # `--service` (NEU-3047): the inference service, the frozen files as a reference, the
    # credits and their changes to rewind to each day's cut, and that cut.
    service: ServiceSource | None = None
    cut: datetime | None = None
    pre_model_only: bool = False
    # `--rep` (NEU-3056): joins the cluster cache key and nothing else.
    rep: int | None = None
    # NEU-3040: the window, when each film entered the catalog, each story's latest and first
    # link verdict, the stories the recheck reopened, and the step each event was created at
    # and each story joined an event at (keyed on the event id as a string).
    start: datetime = datetime.min.replace(tzinfo=UTC)
    end: datetime = datetime.max.replace(tzinfo=UTC)
    film_ingested_at: Mapping[UUID, datetime] = field(default_factory=dict)
    link_verdicts: dict[UUID, LinkVerdict] = field(default_factory=dict)
    first_verdicts: dict[UUID, LinkVerdict] = field(default_factory=dict)
    rechecked: set[UUID] = field(default_factory=set)
    event_steps: dict[str, datetime] = field(default_factory=dict)
    story_steps: dict[tuple[str, str], datetime] = field(default_factory=dict)


async def replay_step(
    factory: async_sessionmaker[AsyncSession],
    run: Run,
    *,
    step: Step,
    due: Sequence[UUID],
    index: CandidateIndex,
    rule_on: bool,
    link_only: bool = False,
) -> None:
    """Link the step's stories, then, if the step clusters, cluster every film with linked,
    unclustered stories.

    The step's stories are those of `due` still pending, published within the recency window
    of its instant, as `run_link_ingest` selects them; a daily step of `hourly-recheck` first
    reopens the rejections D-3040.2 rechecks, and links them first. A story whose batch failed
    stays `pending` and is linked again at the next step, as it would be by production's next
    run; a film whose cluster call failed is clustered again too."""
    arrangement = run.arrangement
    reopened = await _recheck(factory, run, step=step, index=index) if step.recheck else []
    async with factory() as s:
        pending = (
            await s.scalars(
                select(Story.id)
                .where(
                    Story.id.in_({*due, *reopened}),
                    Story.link_status == "pending",
                    func.coalesce(Story.published_at, Story.fetched_at)
                    >= step.at - timedelta(days=arrangement.recency_days),
                )
                .order_by(Story.fetched_at, Story.id)
            )
        ).all()
    first = set(reopened)
    pending = [i for i in pending if i in first] + [i for i in pending if i not in first]

    for i in range(0, len(pending), arrangement.batch_size):
        await _link_batch(
            factory,
            run,
            story_ids=pending[i : i + arrangement.batch_size],
            day=step.day,
            index=index,
            rule_on=rule_on,
        )
    await _record_verdicts(factory, run, story_ids=pending, at=step.at)
    run.tally.recheck_linked += sum(
        1
        for i in reopened
        if (v := run.link_verdicts.get(i)) is not None and v.at == step.at and v.status == "linked"
    )
    if link_only or not step.cluster:
        return
    day = step.day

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
    for film_id in film_ids:
        if film_id is not None:
            await _cluster_film(factory, run, film_id=film_id, day=day)
    await _record_publication(factory, run, at=step.at)


async def _recheck(
    factory: async_sessionmaker[AsyncSession], run: Run, *, step: Step, index: CandidateIndex
) -> list[UUID]:
    """Reopen each rejection D-3040.2 rechecks: recheckable, still inside the recency window,
    and offered at this step a film that entered the catalog since its verdict. The offered
    films are read as the link batch reads them, the ranker's top k after the people source."""
    arrangement = run.arrangement
    candidates = [i for i, v in run.link_verdicts.items() if recheckable(v)]
    if not candidates:
        return []
    reopened: list[UUID] = []
    async with factory() as s:
        stories = (
            await s.scalars(
                select(Story).where(
                    Story.id.in_(candidates),
                    Story.link_status == "rejected",
                    func.coalesce(Story.published_at, Story.fetched_at)
                    >= step.at - timedelta(days=arrangement.recency_days),
                )
            )
        ).all()
        for story in stories:
            retrieved = select_candidates(
                index,
                headline=story.title,
                dek=story_dek(story),
                threshold=arrangement.threshold,
                limit=arrangement.limit,
            )
            widened = with_people_films(arrangement, story.url, retrieved, index, run.inputs)
            offered = offered_set(arrangement, story.url, widened, run.inputs)
            if should_recheck(run.link_verdicts[story.id], offered.film_ids, run.film_ingested_at):
                reopen(story)
                reopened.append(story.id)
        await s.commit()
    run.rechecked.update(reopened)
    run.tally.rechecked += len(reopened)
    return reopened


async def _record_verdicts(
    factory: async_sessionmaker[AsyncSession],
    run: Run,
    *,
    story_ids: Sequence[UUID],
    at: datetime,
) -> None:
    """The link verdict each of the step's stories reached, at the step's instant. A story
    whose batch failed is still pending and has none yet."""
    if not story_ids:
        return
    async with factory() as s:
        rows = (
            await s.execute(
                select(
                    Story.id,
                    Story.link_status,
                    Story.film_id,
                    Story.link_note,
                    Story.link_decided_by,
                ).where(Story.id.in_(story_ids), Story.link_status != "pending")
            )
        ).all()
    for story_id, status, film_id, note, decided_by in rows:
        verdict = LinkVerdict(at, status, film_id, note, decided_by)
        run.link_verdicts[story_id] = verdict
        run.first_verdicts.setdefault(story_id, verdict)


async def _record_publication(
    factory: async_sessionmaker[AsyncSession], run: Run, *, at: datetime
) -> None:
    async with factory() as s:
        rows = (
            await s.execute(
                select(EventStory.event_id, Story.url, Event.created_at)
                .join(Story, Story.id == EventStory.story_id)
                .join(Event, Event.id == EventStory.event_id)
                .where(Story.fetched_at >= run.start, Story.fetched_at < run.end)
            )
        ).all()
    record_publication(run.event_steps, run.story_steps, rows, at, run.start)


async def _cluster_film(
    factory: async_sessionmaker[AsyncSession], run: Run, *, film_id: UUID, day: date
) -> None:
    """One film's cluster call, as `cluster_film_events` makes it, with the news-value
    instructions where the split moves news value there, and the reply reused from the cache
    when an earlier run asked the same question.

    Under a NEU-3056 arm the instructions are the arm's (`cluster_extraction_arms`). Under
    `split` the kept stories' names come from a second call, merged into the grouping reply
    before the groups are applied, so `joining_names` reads the second call's answer
    (D-3056.3)."""
    arrangement = run.arrangement
    calls, extract_calls = CallLog(), CallLog()
    cached = extract_cached = False
    n_stories: int | None = None
    run.tally.cluster_films += 1
    try:
        async with factory() as s:
            built = await build_cluster_request(
                s,
                film_id=film_id,
                attach_limit=arrangement.attach_limit,
                run_date=day,
                max_tokens=arrangement.cluster_max_tokens,
            )
            if built is None:
                return
            prompt, plan = built
            n_stories = len(plan.unclustered_story_ids)
            # The cluster-news prompt is production's choice since NEU-3047: it reads the new
            # stories' `link_basis`, which the identity link call below wrote `identity`.
            prompt = arms.arm_prompt(arrangement.cluster_arm, prompt)
            result, cached, key = await _ask(
                run,
                calls,
                provider=arrangement.cluster_provider,
                model=arrangement.cluster_model,
                prompt=prompt,
            )
            raw = result.text
            extract: tuple[CallResult, bool, str] | None = None
            if arrangement.cluster_arm == "split":
                raw, extract = await _split_extraction(
                    run, extract_calls, prompt, result, n_stories
                )
                extract_cached = extract is not None and extract[1]
            try:
                await apply_cluster_decisions(
                    s,
                    plan=plan,
                    raw=raw,
                    dedup_days=arrangement.dedup_days,
                    release_change_window_days=arrangement.release_change_window_days,
                    story_confirm_days=arrangement.story_confirm_days,
                )
            except ClusterParseError:
                calls.set_parse_ok(False)
                raise
            calls.set_parse_ok(True)
            await s.commit()
            if run.cluster_cache:
                if not cached:
                    run.cluster_cache.put(key, result)
                if extract is not None and not extract_cached:
                    run.cluster_cache.put(extract[2], extract[0])
    except Exception:
        log.exception("%s: clustering failed for film %s", day, film_id)
        run.tally.cluster_films_failed += 1
    finally:
        run.replies.write(
            calls.results,
            day=day,
            stage="cluster",
            provider=arrangement.cluster_provider,
            model=arrangement.cluster_model,
            cached=cached,
            n_stories=n_stories,
            film_id=str(film_id),
        )
        if extract_calls.results:
            assert arrangement.extract_provider and arrangement.extract_model
            run.replies.write(
                extract_calls.results,
                day=day,
                stage=EXTRACT_STAGE,
                provider=arrangement.extract_provider,
                model=arrangement.extract_model,
                cached=extract_cached,
                n_stories=n_stories,
                extraction_only=True,
                film_id=str(film_id),
            )


# `split`'s second call's stage name in `replies.jsonl` and `summary.json` (NEU-3056): the
# harness's, not a member of the production stage set, which is closed.
EXTRACT_STAGE = "extract"


async def _ask(
    run: Run, calls: CallLog, *, provider: str, model: str, prompt: Prompt
) -> tuple[CallResult, bool, str]:
    """A cluster-stage call, from the cache when this run's repeat asked it before: the
    result, whether it was cached, and its cache key."""
    cache = run.cluster_cache
    key = cache.key(provider, model, prompt, run.rep) if cache else ""
    hit = cache.get(key) if cache else None
    if hit is not None:
        return calls.record(hit), True, key
    result = await run.gateway.for_stage("cluster").complete_call(
        model=model, prompt=prompt, calls=calls
    )
    return result, False, key


async def _split_extraction(
    run: Run, calls: CallLog, prompt: Prompt, grouping: CallResult, n_stories: int
) -> tuple[str, tuple[CallResult, bool, str] | None]:
    """`split`'s second call and the merged reply (D-3056.3). A grouping reply that does not
    parse is returned as it is, for `apply_cluster_decisions` to refuse; one that keeps no
    story makes no second call. A second reply that does not parse raises, and the film fails
    as a cluster parse failure does: nothing applied, its stories left unclustered."""
    arrangement = run.arrangement
    assert arrangement.extract_provider == arrangement.cluster_provider, (
        "the second call rides on the cluster stage's provider"
    )
    assert arrangement.extract_provider and arrangement.extract_model
    kept = arms.grouping_kept(grouping.text, n_stories)
    if kept is None:
        return grouping.text, None
    if not kept:
        run.tally.extract_skipped_no_kept += 1
        return arms.merged_reply(grouping.text, None), None
    asked = await _ask(
        run,
        calls,
        provider=arrangement.extract_provider,
        model=arrangement.extract_model,
        prompt=arms.extraction_prompt(prompt.user, kept, prompt.max_tokens),
    )
    try:
        data = arms.parse_extraction(asked[0].text)
    except arms.ExtractionParseError:
        calls.set_parse_ok(False)
        run.tally.extract_parse_failed += 1
        raise
    calls.set_parse_ok(True)
    return arms.merged_reply(grouping.text, data), asked


async def _service_inputs(
    run: Run, s: AsyncSession, retrieved: Sequence[tuple[Story, CandidateSet]]
) -> None:
    """Score the batch's stories with candidates through the service, and write its answers
    into `run.inputs` where the frozen files' would be: the news score, the spans, and the
    ranker's top k. A classifier rejection is never ranked, so its retrieval order stands in
    for one, and `pre_model_rejection` rejects it as `news-classifier` all the same."""
    service = run.service
    assert service is not None and run.cut is not None
    if not retrieved:
        return
    cut = run.cut
    rewound: dict[UUID, list[Credit]] = {}
    for _, candidates in retrieved:
        for c in candidates.candidates:
            film_id = c.film.film_id
            if film_id not in rewound:
                rewound[film_id] = credits_at(
                    service.credits.get(film_id, ()), service.changes.get(film_id, ()), cut
                )
    rows = [
        story_row(
            story_id=story.url,
            title=story.title,
            dek=story_dek(story),
            candidates=candidates,
            tmdb_by_film=service.tmdb_by_film,
            credits_by_film=rewound,
        )
        for story, candidates in retrieved
    ]
    reply = await service.client.score(cut.date(), rows)
    tally, inputs, ref = run.tally, run.inputs, service.reference
    tally.service_cpu_seconds += reply.cpu_seconds
    assert isinstance(inputs.news, dict) and isinstance(inputs.ranks, dict)
    assert isinstance(inputs.spans, dict) and isinstance(inputs.rank_scores, dict)
    for story, candidates in retrieved:
        answer = reply.stories[story.url]
        tally.service_scored += 1
        tally.service_rejected += answer.rejected
        inputs.news[story.url] = answer.news_score
        inputs.spans[story.url] = {"spans": list(answer.spans), "matched_film_ids": []}
        inputs.ranks[story.url] = (
            [str(f) for f in candidates.film_ids] if answer.rejected else list(answer.film_ids)
        )
        inputs.rank_scores[story.url] = list(answer.scores)
        frozen = ref.news.get(story.url)
        if frozen is not None and (frozen < service.cutoff) != answer.rejected:
            tally.service_rejection_diffs += 1
        frozen_order = ref.ranks.get(story.url)
        if frozen_order is not None and not answer.rejected and frozen is not None:
            if frozen >= service.cutoff:
                tally.service_top_k_compared += 1
                if list(frozen_order[: service.k]) != list(answer.film_ids):
                    tally.service_top_k_diffs += 1


async def _link_batch(
    factory: async_sessionmaker[AsyncSession],
    run: Run,
    *,
    story_ids: Sequence[UUID],
    day: date,
    index: CandidateIndex,
    rule_on: bool,
) -> None:
    """One batch as production's link stage runs it, with the arrangement's pre-model steps:
    zero-candidate, pruning, rule and rejecter decisions commit before any call, so a failed
    call takes back only the model's verdicts. The news gate of `gate>link` is asked next,
    then the link call, each only for the stories no cached answer covers."""
    arrangement, tally = run.arrangement, run.tally
    tally.link_batches += 1
    async with factory() as s:
        stories = (await s.scalars(select(Story).where(Story.id.in_(story_ids)))).all()
        batch: list[StoryCandidates] = []
        retrieved_sets: dict[UUID, CandidateSet] = {}
        settled: list[Story] = []
        zero: list[Story] = []
        for story in stories:
            retrieved = select_candidates(
                index,
                headline=story.title,
                dek=story_dek(story),
                threshold=arrangement.threshold,
                limit=arrangement.limit,
            )
            if retrieved.is_empty:
                zero.append(story)
                continue
            retrieved_sets[story.id] = retrieved
        if run.service is not None:
            await _service_inputs(
                run, s, [(st, retrieved_sets[st.id]) for st in stories if st.id in retrieved_sets]
            )
        for story in stories:
            if story.id not in retrieved_sets:
                continue
            retrieved = retrieved_sets[story.id]
            widened = with_people_films(arrangement, story.url, retrieved, index, run.inputs)
            offered = offered_set(arrangement, story.url, widened, run.inputs)
            tally.ranking_gaps.update(ranking_gaps(arrangement, story.url, widened, run.inputs))
            batch.append(StoryCandidates(story=story, candidates=offered))
        tally.zero_candidate += reject_zero_candidate_stories(zero)
        settled += zero
        if rule_on:
            # The rule reads the candidates as retrieved, as production's does: it is frozen.
            verdicts_here = [
                (e.story, decide(e.story.title, story_dek(e.story), retrieved_sets[e.story.id]))
                for e in batch
            ]
            rejected = [(st, v) for st, v in verdicts_here if v.outcome == "reject"]
            tally.rule_rejected += apply_rule_rejections(rejected)
            skipped = {st.id for st, _ in rejected}
            settled += [st for st, _ in rejected]
            batch = [e for e in batch if e.story.id not in skipped]
        to_classify = []
        for e in batch:
            note = pre_model_rejection(arrangement, e.story.url, e.candidates, run.inputs)
            if note is None:
                to_classify.append(e)
            else:
                # The classifier is its own decider, as production records it (D-3047.8).
                decider = "classifier" if note == CLASSIFIER_REJECT_NOTE else "rule"
                reject_pre_model(e.story, note, decided_by=decider)
                tally.pre_model_rejected[note] += 1
                settled.append(e.story)
        await s.commit()
        for story in settled:
            run.verdicts[story.id] = None

        if arrangement.split == "gate>link" and arrangement.gate_model is not None:
            to_classify = await _gate(run, s, to_classify, day=day)
            await s.commit()
        if arrangement.identity_cutoff is not None:
            undecided = []
            for e in to_classify:
                decided = identity_decision(arrangement, e.story.url, e.candidates, run.inputs)
                if decided is None:
                    undecided.append(e)
                    continue
                link_by_ranker(e.story, *decided)
                run.verdicts[e.story.id] = decided[0]
                tally.identity_decided += 1
            to_classify = undecided
            await s.commit()
        tally.stories_offered += len(to_classify)
        tally.candidates_offered += sum(len(e.candidates.candidates) for e in to_classify)
        if run.pre_model_only:
            # No model call: the kept stories are set aside in the scratch copy, so a later day
            # does not score them again, and counted.
            for e in to_classify:
                reject_pre_model(e.story, "pre-model-only-kept")
            tally.pre_model_only_kept += len(to_classify)
            await s.commit()
            return
        try:
            await _link_call(run, to_classify, day=day)
            await s.commit()
        except Exception:
            log.exception("%s: link batch of %d stories failed", day, len(to_classify))
            tally.link_batches_failed += 1
            await s.rollback()
        else:
            for e in to_classify:
                run.verdicts[e.story.id] = e.story.film_id


async def _gate(
    run: Run, s: AsyncSession, batch: list[StoryCandidates], *, day: date
) -> list[StoryCandidates]:
    """The model news gate: stories it judges not production news are rejected, noted
    `pre-model:news-gate`, and the rest go on to the identity link call. A failed gate call
    passes every story on, so it never loses one."""
    arrangement = run.arrangement
    assert arrangement.gate_provider and arrangement.gate_model
    keys = {e.story.id: gate_verdict_key(arrangement, day, e.story) for e in batch}
    answers: dict[UUID, bool] = {}
    for e in batch:
        hit = run.gate_cache.get(keys[e.story.id]) if run.gate_cache else None
        if hit is not None:
            answers[e.story.id] = hit["news"]
            run.replies.add_cached("gate", hit["cost"], Usage(**hit["usage"]))
    ask = [e for e in batch if e.story.id not in answers]
    if ask:
        calls = CallLog()
        try:
            result = await run.gateway.for_stage("resolve").complete_call(
                model=arrangement.gate_model,
                prompt=gate_prompt([e.story for e in ask], day),
                calls=calls,
            )
            news = parse_gate(result.text)
            calls.set_parse_ok(True)
            share = price(
                result.usage,
                rates_for(arrangement.gate_provider, arrangement.gate_model),
                batch=False,
            ) / len(ask)
            usage = _share(result.usage, len(ask))
            fresh = []
            for e in ask:
                answers[e.story.id] = news.get(str(e.story.id), True)
                fresh.append(
                    {
                        "key": keys[e.story.id],
                        "news": answers[e.story.id],
                        "cost": share,
                        "usage": asdict(usage),
                    }
                )
            if run.gate_cache:
                run.gate_cache.put_all(fresh)
        except Exception:
            log.exception("%s: gate call for %d stories failed; all pass", day, len(ask))
            run.tally.gate_calls_failed += 1
            if calls.results:
                calls.set_parse_ok(False)
            for e in ask:
                answers.setdefault(e.story.id, True)
        finally:
            run.replies.write(
                calls.results,
                day=day,
                stage="gate",
                provider=arrangement.gate_provider,
                model=arrangement.gate_model,
                stories=[e.story.url for e in ask],
            )
    kept = []
    for e in batch:
        if answers[e.story.id]:
            kept.append(e)
        else:
            reject_pre_model(e.story, "news-gate", decided_by="model")
            run.tally.gate_rejected += 1
            run.verdicts[e.story.id] = None
    return kept


def _share(usage: Usage, n: int) -> Usage:
    return Usage(
        input_tokens=usage.input_tokens // n,
        output_tokens=usage.output_tokens // n,
        cache_read_input_tokens=usage.cache_read_input_tokens // n,
        cache_creation_input_tokens=usage.cache_creation_input_tokens // n,
    )


def link_basis(arrangement: Arrangement) -> str:
    """What a link records in `link_basis`: `identity` where the cluster call judges news
    value, so production's `build_cluster_request` asks it with the cluster-news prompt. The
    identity link of `gate>link` is not one: its gate already judged news value."""
    if arrangement.split == "identity>cluster-news":
        return LINK_BASIS_IDENTITY
    return LINK_BASIS_FUSED


async def _link_call(run: Run, batch: list[StoryCandidates], *, day: date) -> None:
    """The link call for the stories no cached verdict covers, then the cached verdicts
    applied through `apply_retrieval_link_decisions` as a fresh reply is. Raises when the call
    fails or its reply does not parse, as `link_retrieval_story_batch` does."""
    if not batch:
        return
    arrangement = run.arrangement
    prefix = link_prompt(arrangement, batch[:1], day, run.inputs).stable_prefix
    hints = {
        e.story.id: (
            run.inputs.spans[e.story.url]["unmatched_spans"] if arrangement.untracked_hint else None
        )
        for e in batch
    }
    keys = {
        e.story.id: link_verdict_key(arrangement, prefix, day, e, hints[e.story.id], run.rewound)
        for e in batch
    }
    cached: dict[UUID, dict[str, Any]] = {}
    for e in batch:
        hit = run.link_cache.get(keys[e.story.id]) if run.link_cache else None
        if hit is not None:
            cached[e.story.id] = hit["decision"]
            run.replies.add_cached("link", hit["cost"], Usage(**hit["usage"]))
    ask = [e for e in batch if e.story.id not in cached]
    if ask:
        calls = CallLog()
        try:
            prompt = link_prompt(arrangement, ask, day, run.inputs)
            result = await run.gateway.for_stage("link").complete_call(
                model=arrangement.link_model, prompt=prompt, calls=calls
            )
            try:
                apply_retrieval_link_decisions(
                    raw=result.text,
                    batch=ask,
                    floor=arrangement.floor,
                    basis=link_basis(arrangement),
                )
                decisions = decisions_by_story(result.text, ask)
            except Exception:
                calls.set_parse_ok(False)
                raise
            calls.set_parse_ok(True)
            share = price(
                result.usage,
                rates_for(arrangement.link_provider, arrangement.link_model),
                batch=False,
            ) / len(ask)
            usage = _share(result.usage, len(ask))
            if run.link_cache:
                run.link_cache.put_all(
                    [
                        {
                            "key": keys[e.story.id],
                            "decision": decisions[e.story.id],
                            "cost": share,
                            "usage": asdict(usage),
                        }
                        for e in ask
                        if e.story.id in decisions
                    ]
                )
        finally:
            run.replies.write(
                calls.results,
                day=day,
                stage="link",
                provider=arrangement.link_provider,
                model=arrangement.link_model,
                stories=[e.story.url for e in ask],
            )
    reuse = [e for e in batch if e.story.id in cached]
    if reuse:
        apply_retrieval_link_decisions(
            raw=replayed_reply(cached, reuse),
            batch=reuse,
            floor=arrangement.floor,
            basis=link_basis(arrangement),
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


# --- Stored names (NEU-3056, spec § *What is built*) ---------------------------------------


def _squash(text: str) -> str:
    return " ".join(text.casefold().split())


def span_in_story(span: str | None, title: str, summary: str) -> bool | None:
    """Whether an evidence span appears in what the cluster call was shown of its story, case
    and whitespace aside. None when there is no span. The span itself is not kept: it quotes
    the story."""
    if not span:
        return None
    return _squash(span) in _squash(f"{title}\n{summary}")


def _story_summary(story: Story) -> str:
    return str(story.raw.get("summary", "")) if isinstance(story.raw, dict) else ""


async def stored_names(session: AsyncSession, start: datetime, end: datetime) -> list[dict]:
    """One row per person and organisation the replay stored for a window story: what the
    resolve stage and follows read, with the evidence span reduced to whether it is in the
    story."""
    out: list[dict[str, Any]] = []
    people = await session.execute(
        select(StoryPerson, Story)
        .join(Story, Story.id == StoryPerson.story_id)
        .where(Story.fetched_at >= start, Story.fetched_at < end)
    )
    for person, story in people.all():
        features = person.features or {}
        out.append(
            {
                "kind": "person",
                "url": story.url,
                "film_id": str(story.film_id) if story.film_id else None,
                "name_as_written": person.name_as_written,
                "role": person.role,
                "department": person.department,
                "title_mentioned": features.get("title_mentioned"),
                "event_type": features.get("event_type"),
                "joining": features.get("joining"),
                "evidence_in_story": span_in_story(
                    person.evidence_span, story.title, _story_summary(story)
                ),
                "prompt_version": person.prompt_version,
            }
        )
    entities = await session.execute(
        select(StoryEntity, Story)
        .join(Story, Story.id == StoryEntity.story_id)
        .where(Story.fetched_at >= start, Story.fetched_at < end)
    )
    for entity, story in entities.all():
        features = entity.features or {}
        out.append(
            {
                "kind": entity.kind,
                "url": story.url,
                "film_id": str(story.film_id) if story.film_id else None,
                "name_as_written": entity.name_as_written,
                "title_mentioned": features.get("title_mentioned"),
                "event_type": features.get("event_type"),
                "evidence_in_story": span_in_story(
                    entity.evidence_span, story.title, _story_summary(story)
                ),
                "prompt_version": entity.prompt_version,
            }
        )
    return sorted(out, key=lambda r: (r["url"], r["kind"], r["name_as_written"]))


# The notes `apply_cluster_decisions` rejects a story with (`_reject_group`).
CLUSTER_REJECT_NOTES = frozenset(
    {
        "off-topic",
        "casting-recorded",
        "release-date-uncorroborated",
        "release-date-restated",
        "release-date-unchanged",
    }
)


def _is_cluster_note(note: str | None) -> bool:
    return note is not None and (note in CLUSTER_REJECT_NOTES or note.startswith("stale-stage:"))


# --- Entry point ----------------------------------------------------------------------


def stage_settings(settings: Settings) -> Settings:
    """Effort stays unset on every call, as NEU-3012 benchmarked it (spec § *Arrangements*).
    The news gate rides on the `resolve` stage's provider slot, so its effort is unset too."""
    return settings.model_copy(
        update={"link_effort": None, "cluster_effort": None, "resolve_effort": None}
    )


async def story_outcomes(session: AsyncSession, run: Run) -> list[dict[str, Any]]:
    """Every window story's verdict at the end of the replay, after the cluster stage's
    rejections: what the per-story scores and the rejecter counts read. With its fetch, its
    first link verdict and that verdict's step, and whether the recheck reopened it, for the
    late-film figures (NEU-3040)."""
    rows = await session.execute(
        select(
            Story.id,
            Story.url,
            Story.fetched_at,
            Story.link_status,
            Film.tmdb_id,
            Story.film_id,
            Story.link_note,
        )
        .outerjoin(Film, Film.id == Story.film_id)
        .where(Story.fetched_at >= run.start, Story.fetched_at < run.end)
    )
    out = []
    for story_id, url, fetched_at, status, tmdb_id, film_id, note in rows.all():
        first = run.first_verdicts.get(story_id)
        out.append(
            {
                "url": url,
                "fetched_at": fetched_at.isoformat(),
                "link_status": status,
                "film_id": str(film_id) if film_id else None,
                "tmdb_id": tmdb_id,
                "link_note": note,
                "first_verdict_at": first.at.isoformat() if first else None,
                "first_verdict": None
                if first is None
                else {
                    "status": first.status,
                    "film_id": str(first.film_id) if first.film_id else None,
                    "note": first.note,
                    "decided_by": first.decided_by,
                },
                "rechecked": story_id in run.rechecked,
            }
        )
    return out


async def replay(args: argparse.Namespace) -> dict[str, Any]:
    arrangement = ARRANGEMENTS[args.arrangement]
    start, end = day_start(args.start), day_start(args.end)
    pairs = [
        (arrangement.link_provider, arrangement.link_model),
        (arrangement.cluster_provider, arrangement.cluster_model),
    ]
    if arrangement.gate_provider and arrangement.gate_model:
        pairs.append((arrangement.gate_provider, arrangement.gate_model))
    if arrangement.extract_provider and arrangement.extract_model:
        pairs.append((arrangement.extract_provider, arrangement.extract_model))
    rates = {pair: rates_for(*pair) for pair in pairs}
    inputs = load_step_inputs(
        arrangement,
        spans=args.spans,
        news=args.news_scores,
        ranks=args.ranks,
        people=args.people,
        service=args.service is not None,
    )
    settings = stage_settings(get_settings())
    source = make_url(settings.database_url.get_secret_value())
    scratch = scratch_url(source, arrangement.name, args.cadence)

    counts_before = await row_counts(source)
    await create_scratch(source, scratch)
    log.info("copied %s to %s", source.database, scratch.database)
    engine = create_async_engine(scratch)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    args.out.mkdir(parents=True, exist_ok=True)
    cache_dir = replay_cache(args)
    try:
        async with factory() as s:
            stored = await stored_verdicts(s, start)
            film_ingested_at = {
                film_id: created
                for film_id, created in (await s.execute(select(Film.id, Film.created_at))).all()
            }
            feeds = feeds_by_hour(await read_feeds_runs(s, start, end))
            await rewind(s, start)
            history = await load_credit_history(s)
            seed_credits: dict[UUID, list[Credit]] = {}
            credit_changes: dict[UUID, list[CreditChange]] = {}
            tmdb_by_film: dict[UUID, int | None] = {}
            if args.service is not None:
                seed_credits = await load_seed_credits(s)
                credit_changes = await load_credit_changes(s)
                tmdb_by_film = dict((await s.execute(select(Film.id, Film.tmdb_id))).all())
        window = [s for s in stored if s.fetched_at < end]
        started = run_starts(stored)
        rule_days = rule_reject_days(stored)
        story_days = replay_days(window, args.start, args.end - timedelta(days=1))
        fetched = {s.story_id: s.fetched_at for s in window}
        steps = cadence_steps(args.cadence, args.start, args.end, started, feeds)

        rewound_films: set[UUID] = set()
        overrides = {"link": arrangement.link_provider, "cluster": arrangement.cluster_provider}
        if arrangement.gate_provider:
            overrides["resolve"] = arrangement.gate_provider
        service_health: dict[str, Any] | None = None
        with (args.out / "replies.jsonl").open("w") as out:
            replies = Replies(out, rates)
            async with (
                Gateway(settings, overrides=overrides) as gateway,
                AsyncExitStack() as stack,
            ):
                run = Run(
                    gateway=gateway,
                    arrangement=arrangement,
                    replies=replies,
                    inputs=inputs,
                    link_cache=VerdictCache(cache_dir / "link.jsonl") if cache_dir else None,
                    gate_cache=VerdictCache(cache_dir / "gate.jsonl") if cache_dir else None,
                    cluster_cache=CallCache(cache_dir / "cluster.jsonl") if cache_dir else None,
                    pre_model_only=args.pre_model_only,
                    rep=args.rep,
                    start=start,
                    end=end,
                    film_ingested_at=film_ingested_at,
                )
                if args.service is not None:
                    client = await stack.enter_async_context(MLServiceClient(args.service))
                    service_health = await client.health()
                    run.service = ServiceSource(
                        client=client,
                        credits=seed_credits,
                        changes=credit_changes,
                        tmdb_by_film=tmdb_by_film,
                        reference=inputs,
                        k=int(service_health["k"]),
                        cutoff=float(service_health["cutoff"]),
                    )
                    # The service's answers go where the frozen files' would: mutable, filled
                    # batch by batch.
                    run.inputs = StepInputs(
                        spans={}, news={}, ranks={}, rank_scores={}, people=inputs.people
                    )
                for step in steps:
                    # `daily`'s instant is production's link start that day, or the day's end
                    # when it ran none; its status history only when it ran, as always.
                    run.cut = step.at
                    async with factory() as s:
                        index = without_films_ingested_after(
                            await build_candidate_index(
                                s, as_of=step.day, history_at=step.history_at
                            ),
                            step.at,
                            film_ingested_at,
                        )
                    index, run.rewound = with_credits_rewound(index, history, step.at)
                    rewound_films.update(run.rewound)
                    rule_on = arrangement.rule_reject == "on" or (
                        arrangement.rule_reject == "as-production" and step.day in rule_days
                    )
                    await replay_step(
                        factory,
                        run,
                        step=step,
                        due=due_stories(args.cadence, step, story_days, fetched),
                        index=index,
                        rule_on=rule_on,
                        link_only=args.link_only or args.pre_model_only,
                    )
                    log.info(
                        "%s replayed: %d link calls, %d cluster calls (%d cached), $%.4f so far",
                        step.at.isoformat(timespec="minutes"),
                        replies.calls["link"],
                        replies.calls["cluster"],
                        replies.cached_calls["cluster"],
                        sum(replies.cost.values()),
                    )

        async with factory() as s:
            events = with_steps(
                await published_events(s, start, end), run.event_steps, run.story_steps
            )
            outcomes = await story_outcomes(s, run)
            names = await stored_names(s, start, end)
        with (args.out / "events.jsonl").open("w") as out:
            for row in events:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
        with (args.out / "mentions.jsonl").open("w") as out:
            for row in names:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
        with (args.out / "stories.jsonl").open("w") as out:
            for row in outcomes:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
        # When each film the window added entered the catalog: a story judged before its
        # film's instant here was judged without it (NEU-3040's late films).
        (args.out / "films_added.json").write_text(
            json.dumps(
                {str(f): at.isoformat() for f, at in film_ingested_at.items() if at >= start},
                indent=1,
                sort_keys=True,
            )
            + "\n"
        )
    finally:
        await engine.dispose()
        if not args.keep_scratch:
            await drop_scratch(source, scratch)

    verdicts, tally = run.verdicts, run.tally
    check = compare_verdicts(window, verdicts)
    counts_after = await row_counts(source)
    if counts_after != counts_before:
        log.warning(
            "%s changed during the replay: %s → %s", source.database, counts_before, counts_after
        )
    summary = {
        "arrangement": arrangement_block(arrangement),
        "window": {"from": args.start.isoformat(), "to": args.end.isoformat()},
        # NEU-3040: the cadence, its steps, every cluster call asked (cached or not), and the
        # recheck's reopened stories and how many of them the link call then linked.
        "cadence": args.cadence,
        "steps": len(steps),
        "cluster_calls": replies.calls["cluster"] + replies.cached_calls["cluster"],
        "recheck": {"rechecked": tally.rechecked, "linked": tally.recheck_linked},
        "hold_out": args.hold_out,
        # NEU-3056: which repeat this run is, if any (`--rep`).
        "rep": args.rep,
        "link_only": args.link_only,
        # `--service` and `--pre-model-only` (NEU-3047, D-3047.13): the service, the models it
        # reported, and with the frozen files as reference, how many answers differ.
        "service": args.service,
        "service_models": (service_health or {}).get("models"),
        "pre_model_only": args.pre_model_only,
        "stories": len(window),
        "published_events": len(events),
        "events_created_in_replay": sum(1 for e in events if e["created_in_replay"]),
        "tally": tally.as_json(),
        # Films shown with credits rewound to the day's cut on at least one day (NEU-3039).
        "credits_rewound_films": len(rewound_films),
        "calls": dict(replies.calls),
        "cached_calls": dict(replies.cached_calls),
        "cost_usd": {stage: round(cost, 4) for stage, cost in replies.cost.items()},
        # What the run would have cost with no cache: the monthly projection reads this.
        "cost_usd_uncached": {stage: round(c, 4) for stage, c in replies.uncached.items()},
        # NEU-3056: the same, unrounded, which `spike_score.py extraction` decides on.
        "cost_usd_uncached_exact": dict(replies.uncached),
        "usage_uncached": {stage: asdict(u) for stage, u in replies.usage.items()},
        # NEU-3056: the API's own thinking count by stage, the replies that had none, and the
        # cluster-stage cost by part (`cost_parts`), all uncached.
        "thinking_tokens": dict(replies.thinking),
        "thinking_unknown_calls": dict(replies.thinking_unknown),
        "cost_parts_uncached": {
            stage: {name: round(cost, 6) for name, cost in parts.items()}
            for stage, parts in replies.parts.items()
        },
        "stored_names": dict(Counter(r["kind"] for r in names)),
        # NEU-3056: window stories the cluster call dropped, by note (`off-topic` and the rest).
        "cluster_rejections": dict(
            Counter(
                o["link_note"]
                for o in outcomes
                if o["link_status"] == "rejected" and _is_cluster_note(o["link_note"])
            )
        ),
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


def replay_cache(args: argparse.Namespace) -> Path | None:
    """Where the run's reply cache lives, or None. A hold-out run never reuses a reply:
    NEU-3038 reads `today`'s spread across three runs, which a shared cache would collapse to
    nothing (spec § *The adoption rule*)."""
    return None if args.hold_out else args.cache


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
    parser.add_argument("--spans", type=Path, default=None, help="ml/ tagged spans (JSONL)")
    parser.add_argument(
        "--news-scores", type=Path, default=None, help="ml/ news-value scores (JSONL)"
    )
    parser.add_argument("--ranks", type=Path, default=None, help="ml/ ranker orders (JSONL)")
    parser.add_argument(
        "--people", type=Path, default=None, help="ml/ people source's films (JSONL, NEU-3039)"
    )
    parser.add_argument(
        "--cache",
        type=Path,
        default=Path("replays/cache"),
        help="reuse answers to questions an earlier run asked (default replays/cache); "
        "off with --hold-out",
    )
    parser.add_argument("--no-cache", dest="cache", action="store_const", const=None)
    parser.add_argument(
        "--rep",
        type=int,
        default=None,
        help="which repeat this run is: joins the cluster cache key and nothing else, so each "
        "repeat asks the cluster call afresh and a crashed one resumes from its own (NEU-3056)",
    )
    parser.add_argument(
        "--service",
        default=None,
        help="the inference service's URL: it answers the news scores, spans and ranks through "
        "the link stage's builder and client; --news-scores and --ranks become a reference "
        "(NEU-3047)",
    )
    parser.add_argument(
        "--pre-model-only",
        action="store_true",
        help="with --service: score the window and make no model call; the summary counts the "
        "answers that differ from the reference files",
    )
    parser.add_argument(
        "--cadence",
        choices=CADENCES,
        default="daily",
        help="when link and cluster run (NEU-3040); daily, the default, replays as production",
    )
    args = parser.parse_args(argv)
    if args.pre_model_only and args.service is None:
        parser.error("--pre-model-only needs --service")
    if args.cadence != "daily" and args.service is not None:
        parser.error("an hourly cadence reads the saved scores and ranks, not --service")
    if args.end is None:
        args.end = args.start + timedelta(days=1)
    if args.out is None:
        name = run_name(args.arrangement, args.cadence)
        rep = f"_rep{args.rep}" if args.rep is not None else ""
        args.out = Path("replays") / f"{name}_{args.start}_{args.end}{rep}"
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
