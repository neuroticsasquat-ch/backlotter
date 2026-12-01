"""Credits snapshots: the enumerate phase's per-person record of what TMDB answered (spec §4.4,
NEU-2651, CONTEXT.md). They serve two purposes.

- **Resume.** A sweep that dies partway reruns without asking again for anyone it reached,
  inside `SWEEP_ENUMERATE_REUSE_HOURS`.
- **The staggered weekly walk** (ADR-0013 as amended 2026-12-01, NEU-2704). A person is asked
  again only on their own day of a `SWEEP_ENUMERATE_REWALK_DAYS` cycle, or once their snapshot
  is older than the whole cycle. `RewalkSchedule` is that rule.

The table is `ingest.sweep_credits_snapshot`. These functions are the whole of its access:
the phase loads the fresh rows once, writes one row per person it fetches, deletes the row of
a person TMDB answers 404 for, and prunes stale rows after a loop that ran to the end. Callers
own the transaction, as everywhere else.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.ingest.models import SweepCreditsSnapshot
from upmovies.ingest.sweep.seeds import SeedAttachment


@dataclass(frozen=True)
class StoredCredits:
    """One snapshot as the loop reads it back: the flag it was built under, and its
    attachments."""

    followed: bool
    attachments: list[dict]

    def seed_attachments(self, person_id: int) -> list[SeedAttachment]:
        return [
            SeedAttachment(a["tmdb_id"], a["title"], person_id, a["role"]) for a in self.attachments
        ]


@dataclass(frozen=True)
class RewalkSchedule:
    """When each person's snapshot stops being reusable: one clock for a whole phase.

    Every person has a **walk day**, the days on which `(today - person_id) % rewalk_days` is
    0. That spreads the enumerated people evenly over the cycle, so about a seventh of them
    come due each day rather than all of them on one day a week. A weekly batch would put
    the whole ~30,000-request walk back on one day of the TMDB budget shared with tvbf.

    On their walk day a person's snapshot is reused only inside the resume window: what made
    them due is the day, and only a rerun of the run that already asked them should skip
    them. On any other day it is reused until it is a whole cycle old. That second bound is
    what catches a person whose walk-day run failed: the next day's run walks them.

    A person with no snapshot at all is walked whatever the day. That is how a new seed or a
    new follow is walked the day they appear.

    `rewalk_days=1` makes every day everyone's walk day, which is the daily walk that came
    before the amendment, resume window and all.
    """

    now: datetime
    today: date
    rewalk_days: int
    reuse_hours: int

    def is_walk_day(self, person_id: int) -> bool:
        return (self.today.toordinal() - person_id) % self.rewalk_days == 0

    def fresh_after(self, person_id: int) -> datetime:
        """A snapshot of this person fetched after this instant is reused."""
        if self.is_walk_day(person_id):
            return self.now - timedelta(hours=self.reuse_hours)
        return self.oldest

    @property
    def oldest(self) -> datetime:
        """The earliest `fresh_after` of anyone. A snapshot at or before it is no use to any
        person, today or later, because every bound only moves forward."""
        return self.now - timedelta(days=self.rewalk_days)


async def load_fresh_snapshots(
    session: AsyncSession, *, schedule: RewalkSchedule
) -> dict[int, StoredCredits]:
    """Every snapshot the schedule still lets its person reuse, by person.

    One query for the whole seed set, filtered by the oldest bound anyone has, and then per
    person here: the table is pruned to roughly the seed set, and an `IN` over 30,000 ids would
    sit near asyncpg's 32,767-parameter ceiling. The caller drops anyone no longer in the seed
    set."""
    rows = await session.execute(
        select(
            SweepCreditsSnapshot.person_id,
            SweepCreditsSnapshot.fetched_at,
            SweepCreditsSnapshot.followed,
            SweepCreditsSnapshot.attachments,
        ).where(SweepCreditsSnapshot.fetched_at > schedule.oldest)
    )
    return {
        person_id: StoredCredits(followed=followed, attachments=attachments)
        for person_id, fetched_at, followed, attachments in rows.tuples()
        if fetched_at > schedule.fresh_after(person_id)
    }


async def save_snapshot(
    session: AsyncSession,
    person_id: int,
    attachments: list[SeedAttachment],
    *,
    followed: bool,
    fetched_at: datetime,
) -> None:
    """Upsert one person's snapshot. An empty `attachments` is saved too: "no undated credit"
    is an answer worth reusing, and it is most people's."""
    payload = [{"tmdb_id": a.tmdb_id, "title": a.title, "role": a.role} for a in attachments]
    stmt = insert(SweepCreditsSnapshot).values(
        person_id=person_id, fetched_at=fetched_at, followed=followed, attachments=payload
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[SweepCreditsSnapshot.person_id],
            set_={
                "fetched_at": stmt.excluded.fetched_at,
                "followed": stmt.excluded.followed,
                "attachments": stmt.excluded.attachments,
            },
        )
    )


async def delete_snapshot(session: AsyncSession, person_id: int) -> None:
    """Drop the snapshot of a person TMDB no longer holds. A tombstoned person leaves the seed
    set, so the row would never be read again; deleting it keeps the table honest."""
    await session.execute(
        delete(SweepCreditsSnapshot).where(SweepCreditsSnapshot.person_id == person_id)
    )


async def prune_stale_snapshots(session: AsyncSession, *, schedule: RewalkSchedule) -> int:
    """Delete every snapshot no person can reuse again; returns how many went.

    That is a snapshot older than the whole re-walk cycle (`RewalkSchedule.oldest`), not one
    older than the resume window: a person off their walk day reads a snapshot up to a cycle
    old. This is what stops rows of people who have left the seed set from accumulating. Only
    after a loop that ran to the end: an aborted one has no business deciding what the next run
    may reuse."""
    result = await session.execute(
        delete(SweepCreditsSnapshot).where(SweepCreditsSnapshot.fetched_at <= schedule.oldest)
    )
    return result.rowcount  # pyright: ignore[reportAttributeAccessIssue]
