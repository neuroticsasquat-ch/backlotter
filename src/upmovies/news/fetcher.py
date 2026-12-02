"""Feed fetcher: pull each enabled `news.feed` row, parse RSS/Atom, normalize entries, and
land them in `news.story` deduped by `url`. Per-feed error isolation — one bad feed never
fails the whole run; each feed's outcome lands on its own row (ADR-0032, AF-4). Wires into
the ingest_run tracker (kind `feeds`), mirroring the TMDB ingestion service so the
orchestration layer can drive both pipelines uniformly.

ToS-clean: feeds only, no article-body scraping. `film_id` stays null — entity linking
is a later project."""

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from time import struct_time
from typing import Any, NamedTuple
from uuid import UUID

import feedparser
import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.ingest.runs import finalize_run, record_progress
from upmovies.news.models import Feed, Story

log = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

# Entry keys worth retaining verbatim in `story.raw` for later entity-linking work.
_RAW_KEYS = ("title", "link", "summary", "published", "updated", "id", "author", "source")

# Identify ourselves to feed hosts. Some (e.g. Empire's onebauer/CloudFront host)
# reject the bare `python-httpx/...` default UA with a 403, and politely-behaved
# feed readers are expected to send a contactable User-Agent anyway. The admin save-time URL
# check sends the same one (AF-8), so a host that refuses it refuses the check too.
USER_AGENT = (
    "UpcomingMoviesBot/1.0 (+https://github.com/neuroticsasquat-ch/upcoming-movies-backend)"
)


# `news.feed.last_fetch_error` holds the exception type and message, cut to this length (AF-4).
_FETCH_ERROR_MAX_CHARS = 500

NO_ENABLED_FEEDS_ERROR = "no enabled feeds"


class _FeedRow(NamedTuple):
    """What the run needs of a feed row, read once at the start (AF-4) — plain values, so the
    loop holds nothing tied to the session that loaded them."""

    id: UUID
    name: str
    url: str


@dataclass
class StoryEntry:
    source: str
    url: str
    title: str
    published_at: datetime | None
    raw: dict[str, Any]


@dataclass
class FeedsIngestResult:
    feeds_processed: int
    feeds_failed: int
    stories_inserted: int


@asynccontextmanager
async def _owned_session(session_factory: SessionFactory) -> AsyncIterator[AsyncSession]:
    async with session_factory() as s:
        yield s


def _published_at(entry: Any) -> datetime | None:
    parsed: struct_time | None = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed is None:
        return None
    return datetime(parsed[0], parsed[1], parsed[2], parsed[3], parsed[4], parsed[5], tzinfo=UTC)


class ParsedFeed(NamedTuple):
    """One body, parsed. `is_feed` is false when feedparser recognised no RSS/Atom format at
    all (an HTML page, junk), which the save-time URL check reports apart from a real feed
    with nothing in it (AF-8)."""

    is_feed: bool
    entries: list[StoryEntry]


def parse_feed(source: str, content: str | bytes) -> list[StoryEntry]:
    """Parse one feed's body into normalized entries. Tolerant of junk — feedparser
    returns no entries for unparseable content rather than raising. Entries missing a
    url or title are dropped (both are NOT NULL, and url is the dedupe key)."""
    return parse_feed_document(source, content).entries


def parse_feed_document(source: str, content: str | bytes) -> ParsedFeed:
    """`parse_feed`, also saying whether the body was a feed at all."""
    parsed = feedparser.parse(content)
    entries: list[StoryEntry] = []
    for entry in parsed.entries:
        url = entry.get("link")
        title = entry.get("title")
        if not isinstance(url, str) or not isinstance(title, str) or not url or not title:
            continue
        entries.append(
            StoryEntry(
                source=source,
                url=url,
                title=title,
                published_at=_published_at(entry),
                raw={k: entry[k] for k in _RAW_KEYS if k in entry},
            )
        )
    return ParsedFeed(is_feed=bool(parsed.get("version")), entries=entries)


def drop_stale(entries: Sequence[StoryEntry], *, cutoff: datetime) -> list[StoryEntry]:
    return [e for e in entries if e.published_at is None or e.published_at >= cutoff]


async def upsert_stories(
    session: AsyncSession, entries: Sequence[StoryEntry], *, feed_id: UUID
) -> int:
    """Insert new stories from one feed, skipping any whose url already exists. Each row
    carries the feed's id beside its name (AF-2). Returns the count of rows actually
    inserted. Caller owns the transaction."""
    # Collapse intra-feed url duplicates so a single INSERT can't violate the unique
    # index against itself; existing rows are handled by ON CONFLICT DO NOTHING.
    by_url: dict[str, StoryEntry] = {}
    for entry in entries:
        by_url.setdefault(entry.url, entry)
    if not by_url:
        return 0
    values = [
        {
            "source": e.source,
            "feed_id": feed_id,
            "url": e.url,
            "title": e.title,
            "published_at": e.published_at,
            "raw": e.raw,
        }
        for e in by_url.values()
    ]
    stmt = (
        insert(Story)
        .values(values)
        .on_conflict_do_nothing(index_elements=[Story.url])
        .returning(Story.id)
    )
    result = await session.execute(stmt)
    return len(result.scalars().all())


async def _enabled_feeds(session_factory: SessionFactory) -> list[_FeedRow]:
    async with _owned_session(session_factory) as s:
        rows = await s.execute(
            select(Feed.id, Feed.name, Feed.url).where(Feed.enabled).order_by(Feed.name)
        )
        return [_FeedRow(*row) for row in rows.all()]


async def _record_feed_health(
    session: AsyncSession, feed_id: UUID, *, error: Exception | None
) -> None:
    """Write one feed's last-fetch columns (AF-4). `last_succeeded_at` moves only on
    success. Caller owns the transaction — the run commits this with the feed's stories."""
    now = datetime.now(UTC)
    values: dict[str, object]
    if error is None:
        values = {
            "last_fetched_at": now,
            "last_fetch_status": "ok",
            "last_succeeded_at": now,
            "last_fetch_error": None,
        }
    else:
        values = {
            "last_fetched_at": now,
            "last_fetch_status": "failed",
            "last_fetch_error": f"{type(error).__name__}: {error}"[:_FETCH_ERROR_MAX_CHARS],
        }
    await session.execute(update(Feed).where(Feed.id == feed_id).values(**values))


async def run_feeds_ingest(
    *,
    session_factory: SessionFactory,
    run_id: UUID,
    recency_days: int,
    timeout: float = 30.0,
) -> FeedsIngestResult:
    """Fetch every enabled feed once. The list is read at the start, ordered by name, so a
    feed disabled mid-run is still fetched by this run (AF-4). No enabled feed at all is a
    misconfiguration, not a quiet day: the run finalizes `failed` (AF-5). A run where every
    feed fails still finalizes `succeeded` (AF-12) — the feed rows are where that shows."""
    cutoff = datetime.now(UTC) - timedelta(days=recency_days)
    feeds_processed = 0
    feeds_failed = 0
    stories_inserted = 0

    feeds = await _enabled_feeds(session_factory)
    if not feeds:
        log.error("feeds run has no enabled feed")
        async with _owned_session(session_factory) as s:
            await finalize_run(s, run_id, status="failed", error=NO_ENABLED_FEEDS_ERROR)
            await s.commit()
        return FeedsIngestResult(0, 0, 0)

    async def _ingest_entries(feed: _FeedRow, content: bytes) -> int:
        entries = drop_stale(parse_feed(feed.name, content), cutoff=cutoff)
        async with _owned_session(session_factory) as s:
            inserted = await upsert_stories(s, entries, feed_id=feed.id)
            await record_progress(s, run_id, processed_delta=inserted)
            await _record_feed_health(s, feed.id, error=None)
            await s.commit()
        return inserted

    async def _record_failure(feed: _FeedRow, error: Exception) -> None:
        async with _owned_session(session_factory) as s:
            await record_progress(s, run_id, failed_delta=1)
            await _record_feed_health(s, feed.id, error=error)
            await s.commit()

    async with httpx.AsyncClient(
        timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    ) as client:
        # Per-feed isolation: one bad feed never aborts the run.
        for feed in feeds:
            try:
                resp = await client.get(feed.url)
                resp.raise_for_status()
                stories_inserted += await _ingest_entries(feed, resp.content)
                feeds_processed += 1
            except Exception as e:
                log.exception("feed ingest failed for %s (%s)", feed.name, feed.url)
                feeds_failed += 1
                await _record_failure(feed, e)

    detail = (
        f"{feeds_processed} feeds ok, {feeds_failed} failed, {stories_inserted} stories inserted"
    )
    async with _owned_session(session_factory) as s:
        await finalize_run(s, run_id, status="succeeded", detail=detail)
        await s.commit()

    return FeedsIngestResult(feeds_processed, feeds_failed, stories_inserted)
