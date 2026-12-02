"""Event repair: `repair_drifted_occurred_at` re-derives `occurred_at` for events stamped
earlier than their own earliest surviving story, drift left behind by repairs that ran before
NEU-968 taught the repair path to recompute. Pure DB I/O — the caller owns the commit. Nothing
is written when `apply=False`; the returned report reflects what *would* change.
"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.news.models import Event, EventStory, Story


@dataclass
class OccurredAtDriftReport:
    events_repaired: int
    max_drift_days: int


async def repair_drifted_occurred_at(
    session: AsyncSession, *, apply: bool
) -> OccurredAtDriftReport:
    """One-off repair for events whose `occurred_at` predates their own earliest surviving
    story — drift left behind by repairs that ran before NEU-968 taught the repair path to
    recompute. Idempotent: a second run finds nothing. Scoped deliberately to events that are
    *too early*; an event that is later than its earliest story is a story having joined an
    existing beat, which must not move the beat. Nothing is written when `apply=False`. The
    caller owns the commit."""
    rows = (
        await session.execute(
            select(
                Event.id,
                Event.occurred_at,
                func.min(func.coalesce(Story.published_at, Story.fetched_at)).label("earliest"),
            )
            .join(EventStory, EventStory.event_id == Event.id)
            .join(Story, Story.id == EventStory.story_id)
            .group_by(Event.id, Event.occurred_at)
            .having(
                func.min(func.coalesce(Story.published_at, Story.fetched_at)) > Event.occurred_at
            )
        )
    ).all()

    max_drift = max(((earliest - occurred).days for _eid, occurred, earliest in rows), default=0)
    report = OccurredAtDriftReport(events_repaired=len(rows), max_drift_days=max_drift)
    if not apply:
        return report

    for eid, _occurred, earliest in rows:
        event = await session.get(Event, eid)
        if event is not None:
            event.occurred_at = earliest
    await session.flush()
    return report
