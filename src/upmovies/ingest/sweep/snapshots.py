"""Credits snapshots: the enumerate phase's per-person record of what TMDB answered, so a sweep
that dies partway resumes instead of starting over (spec §4.4, NEU-2651, CONTEXT.md).

The table is `ingest.sweep_credits_snapshot`. These functions are the whole of its access:
the phase loads the fresh rows once, writes one row per person it fetches, deletes the row of
a person TMDB answers 404 for, and prunes stale rows after a loop that ran to the end. Callers
own the transaction, as everywhere else.
"""

from dataclasses import dataclass
from datetime import datetime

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


async def load_fresh_snapshots(
    session: AsyncSession, *, fresh_after: datetime
) -> dict[int, StoredCredits]:
    """Every snapshot fetched after `fresh_after`, by person.

    One query for the whole seed set, and filtered by age rather than by person: the table is
    pruned to roughly the seed set, and an `IN` over 30,000 ids would sit near asyncpg's
    32,767-parameter ceiling. The caller drops anyone no longer in the seed set."""
    rows = await session.execute(
        select(
            SweepCreditsSnapshot.person_id,
            SweepCreditsSnapshot.followed,
            SweepCreditsSnapshot.attachments,
        ).where(SweepCreditsSnapshot.fetched_at > fresh_after)
    )
    return {
        person_id: StoredCredits(followed=followed, attachments=attachments)
        for person_id, followed, attachments in rows.tuples()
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


async def prune_stale_snapshots(session: AsyncSession, *, fresh_after: datetime) -> int:
    """Delete every snapshot fetched at or before `fresh_after`; returns how many went.

    A stale snapshot is useless by definition, and this is what stops rows of people who have
    left the seed set from accumulating. Only after a loop that ran to the end: an aborted one
    has no business deciding what the next run may reuse."""
    result = await session.execute(
        delete(SweepCreditsSnapshot).where(SweepCreditsSnapshot.fetched_at <= fresh_after)
    )
    return result.rowcount  # pyright: ignore[reportAttributeAccessIssue]
