"""Measure the inference service on the host before the switch (NEU-3047, spec D-3047.14).

Sends the last `--days` (default 7) of production's stories that retrieval finds candidates
for to the service's `/score`, in batches of `--batch` (default 10, `LINK_BATCH_SIZE`), as the
link stage would under `LINK_ARRANGEMENT=identity>cluster-news`: the same index, the same row
builder (`upmovies.link.premodel`) and the same client. It writes nothing and makes no model
call. Run it in the worker container, with the service deployed and the setting still `today`:

    python scripts/measure_ml_service.py --service http://backlotter-ml:8000

It reports stories, wall seconds, stories a second, the service's CPU seconds, its model load
time and its peak memory, and the bars the switch waits on: **at least 0.7 stories a second**
(a 400-story day in under 10 minutes) and **peak memory at or under 3,500 MB**. Under a bar,
the setting is not switched and Tom decides.
"""

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from upmovies.config import get_settings
from upmovies.db import SessionLocal
from upmovies.link.linker import StoryCandidates, story_dek
from upmovies.link.ml_client import MLServiceClient
from upmovies.link.premodel import load_seed_credits, load_tmdb_ids, story_row
from upmovies.link.retrieval.index import build_candidate_index
from upmovies.link.retrieval.select import select_candidates
from upmovies.news.models import Story

MIN_STORIES_PER_SECOND = 0.7
MAX_PEAK_MEMORY_MB = 3500


async def measure(service: str, days: int, batch: int) -> dict[str, Any]:
    settings = get_settings()
    since = datetime.now(UTC) - timedelta(days=days)
    async with SessionLocal() as s:
        index = await build_candidate_index(s)
        stories = (
            await s.scalars(
                select(Story)
                .where(func.coalesce(Story.published_at, Story.fetched_at) >= since)
                .order_by(Story.fetched_at, Story.id)
            )
        ).all()
        entries = []
        for story in stories:
            candidates = select_candidates(
                index,
                headline=story.title,
                dek=story_dek(story),
                threshold=settings.link_retrieval_threshold,
                limit=settings.link_retrieval_max_candidates,
            )
            if not candidates.is_empty:
                entries.append(StoryCandidates(story=story, candidates=candidates))
        film_ids = {c.film.film_id for e in entries for c in e.candidates.candidates}
        credits = await load_seed_credits(s, film_ids)
        tmdb = await load_tmdb_ids(s, film_ids)
    rows = [
        story_row(
            story_id=str(e.story.id),
            title=e.story.title,
            dek=story_dek(e.story),
            candidates=e.candidates,
            tmdb_by_film=tmdb,
            credits_by_film=credits,
        )
        for e in entries
    ]
    today = datetime.now(UTC).date()
    cpu = 0.0
    rejected = 0
    async with MLServiceClient(service) as client:
        before = await client.health()
        t0 = time.perf_counter()
        for i in range(0, len(rows), batch):
            reply = await client.score(today, rows[i : i + batch])
            cpu += reply.cpu_seconds
            rejected += sum(a.rejected for a in reply.stories.values())
        wall = time.perf_counter() - t0
        after = await client.health()
    rate = len(rows) / wall if wall else 0.0
    peak = after.get("peak_memory_mb")
    return {
        "days": days,
        "batch": batch,
        "stories_in_window": len(stories),
        "stories": len(rows),
        "classifier_rejections": rejected,
        "wall_seconds": round(wall, 1),
        "stories_per_second": round(rate, 3),
        "service_cpu_seconds": round(cpu, 1),
        "model_load_seconds": before.get("load_seconds"),
        "memory_mb_before": before.get("memory_mb"),
        "peak_memory_mb": peak,
        "models": after.get("models"),
        "bars": {
            "stories_per_second": {"min": MIN_STORIES_PER_SECOND, "met": rate >= MIN_STORIES_PER_SECOND},
            "peak_memory_mb": {
                "max": MAX_PEAK_MEMORY_MB,
                "met": peak is not None and peak <= MAX_PEAK_MEMORY_MB,
            },
        },
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--service", required=True, help="e.g. http://backlotter-ml:8000")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--batch", type=int, default=10)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    report = asyncio.run(measure(args.service, args.days, args.batch))
    print(json.dumps(report, indent=2))
    bars = report["bars"]
    return 0 if all(b["met"] for b in bars.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
