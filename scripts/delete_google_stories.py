"""One-off: delete the historical Google News stories (NEU-2682, AF-15).

Google News is no longer fetched (ADR-0032), but the stories it brought in remain in
`news.story`. Their `url` is a Google redirect, and the publisher URL lives only in
`resolved_url`, a column NEU-2687 drops; left in place they would point at URLs nothing can
decode. `scripts/cleanup_google_sources.py` already rejected them, so no event should cite
one. This deletes them.

It refuses, and deletes nothing, while any event still cites a Google story: deleting the
story would leave that event without its source. The remedy is
`scripts/cleanup_google_sources.py --apply`, which rejects those stories and repairs their
events; then run this again.

Child rows go by their `ON DELETE CASCADE`: `news.event_story`, `news.story_person`,
`news.story_entity` and `ingest.link_retrieval_probe`. `news.resolution_cache` is keyed by
domain, not by story, and is left alone. Dry run by default; pass --apply to delete.

A dry run prints both numbers (and any citing event ids) and exits 0; it is how the counts
are taken. Only `--apply` exits 1 when an event blocks the delete.

    task shell
    python scripts/delete_google_stories.py            # report only, changes nothing
    python scripts/delete_google_stories.py --apply    # delete, unless an event cites one
"""

import argparse
import asyncio
import sys
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.db import SessionLocal
from upmovies.link.google_cleanup import GOOGLE_SOURCE_PREFIX
from upmovies.news.models import EventStory, Story

_IS_GOOGLE = Story.source.like(f"{GOOGLE_SOURCE_PREFIX}%")


@dataclass
class GoogleStoryDeletion:
    stories: int
    """Google News stories found (and, when `deleted`, deleted)."""
    citing_events: list[UUID]
    """Events that still cite one of them; any at all and nothing is deleted."""
    deleted: bool


async def delete_google_stories(session: AsyncSession, *, apply: bool) -> GoogleStoryDeletion:
    """Count the Google News stories and the events citing them, and — with `apply`, and only
    when no event cites one — delete the stories. The caller owns the commit."""
    stories = (
        await session.execute(select(func.count()).select_from(Story).where(_IS_GOOGLE))
    ).scalar_one()
    citing_events = list(
        (
            await session.execute(
                select(EventStory.event_id)
                .join(Story, Story.id == EventStory.story_id)
                .where(_IS_GOOGLE)
                .distinct()
                .order_by(EventStory.event_id)
            )
        )
        .scalars()
        .all()
    )
    deleted = apply and not citing_events and stories > 0
    if deleted:
        await session.execute(delete(Story).where(_IS_GOOGLE))
    return GoogleStoryDeletion(stories=stories, citing_events=citing_events, deleted=deleted)


async def run(session: AsyncSession, *, apply: bool) -> int:
    """Report, delete and commit; the exit code is 1 when an event blocks the delete."""
    result = await delete_google_stories(session, apply=apply)
    if result.deleted:
        await session.commit()

    mode = "APPLY" if apply else "DRY-RUN (no changes)"
    print(f"delete_google_stories [{mode}]")
    print(f"  Google News stories:   {result.stories}")
    print(f"  events citing them:    {len(result.citing_events)}")
    if result.citing_events:
        for event_id in result.citing_events:
            print(f"    {event_id}")
        print(
            "  nothing deleted: run scripts/cleanup_google_sources.py --apply to reject these "
            "stories and repair their events, then run this again"
        )
        return 1 if apply else 0
    if result.deleted:
        print(f"  deleted {result.stories} stories and their child rows")
    elif not apply:
        print("  (re-run with --apply to delete)")
    return 0


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="delete (default: dry run)")
    args = parser.parse_args(argv)
    async with SessionLocal() as session:
        return await run(session, apply=args.apply)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
