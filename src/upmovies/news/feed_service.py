"""Admin management of `news.feed` rows (ADR-0032, AF-6 to AF-10): list, add, edit,
enable/disable and delete-if-empty, plus the fetch-and-parse check a URL must pass before it
is saved.

The caller owns the transaction: nothing here commits. Errors are raised as `FeedError`
subclasses carrying the API's `detail` code, which `routers/feeds_admin.py` maps to a status.

**The save-time check (AF-8, AF-9).** A new URL is fetched before it is written, with the
scheduled fetcher's User-Agent and its `parse_feed`, so a URL that passes here is one the next
run can read. Only public `https` URLs are fetched: the host must resolve to public addresses
only, and redirects are followed by hand so every hop is held to the same rule. The endpoint is
admin-only, but it is still a server-side fetch of a typed URL. The resolution and the fetch
are separate lookups, so a host that changes its answer between the two (DNS rebinding) is not
caught; an admin typing a hostile URL into their own admin page is not the threat this guards.
The check writes no health columns: those record scheduled fetches only."""

import asyncio
import ipaddress
import socket
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpx
from sqlalchemy import Select, delete, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.news.fetcher import USER_AGENT, parse_feed_document
from upmovies.news.models import Feed, Story

CHECK_TIMEOUT_SECONDS = 15.0
MAX_REDIRECTS = 5


class FeedError(Exception):
    """A refusal the API reports with `code` as its `detail`."""

    code: str = "feed_error"


class FeedNotFound(FeedError):
    code = "feed_not_found"


class FeedNameTaken(FeedError):
    code = "feed_name_taken"


class FeedUrlTaken(FeedError):
    code = "feed_url_taken"


class FeedHasStories(FeedError):
    code = "feed_has_stories"


class FeedUrlInvalid(FeedError):
    code = "feed_url_invalid"


class FeedCheckFailed(FeedError):
    """The URL was fetchable in principle but did not give a usable feed. `reason` is
    written for a person to act on (`HTTP 403`, `timed out`, `not a feed`, …)."""

    code = "feed_check_failed"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# --- The URL check ----------------------------------------------------------------------------


def is_public_address(address: str) -> bool:
    """True for an address a server-side fetch may reach: not loopback, private, link-local,
    multicast, reserved or unspecified. An IPv4-mapped IPv6 address is judged as the IPv4
    address it carries, so `::ffff:127.0.0.1` is loopback."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def resolve_host(host: str) -> list[str]:
    """Every address `host` resolves to. A literal IP resolves to itself."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _require_https(url: str) -> str:
    """Refuse `url` unless it is `https` with a host; return the host."""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 -- raises on a port out of range
    except ValueError as err:  # a malformed netloc, such as an unclosed IPv6 bracket
        raise FeedUrlInvalid() from err
    if parts.scheme != "https" or not parts.hostname:
        raise FeedUrlInvalid()
    return parts.hostname


async def _require_public_https(url: str) -> None:
    """Refuse `url` unless it is `https` and its host resolves only to public addresses
    (AF-9). A host that does not resolve at all is a failed check, not an invalid URL: the
    person can act on "host not found" by fixing a typo."""
    host = _require_https(url)
    try:
        addresses = await resolve_host(host)
    except OSError as err:
        raise FeedCheckFailed("host not found") from err
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise FeedUrlInvalid()


async def check_feed_url(url: str) -> None:
    """Fetch `url` and refuse it unless it is a feed with at least one entry that has a URL
    and a title (AF-8). Redirects are followed by hand, up to `MAX_REDIRECTS`, each hop
    validated like the first (AF-9). `CHECK_TIMEOUT_SECONDS` bounds the whole check, every
    lookup and hop included, since httpx's own timeout applies per phase of one request."""
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            content = await _fetch_public(url)
    except TimeoutError as err:
        raise FeedCheckFailed("timed out") from err
    parsed = parse_feed_document(url, content)
    if not parsed.is_feed:
        raise FeedCheckFailed("not a feed")
    if not parsed.entries:
        raise FeedCheckFailed("feed has no entries")


async def _fetch_public(url: str) -> bytes:
    """GET `url`, following redirects by hand so each hop is held to `_require_public_https`.
    Returns the final body; any other outcome raises a `FeedError`."""
    await _require_public_https(url)
    async with httpx.AsyncClient(
        timeout=CHECK_TIMEOUT_SECONDS,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                resp = await client.get(current)
            except httpx.TimeoutException as err:
                raise FeedCheckFailed("timed out") from err
            except httpx.InvalidURL as err:
                raise FeedUrlInvalid() from err
            except httpx.HTTPError as err:
                raise FeedCheckFailed("could not connect") from err
            location = resp.headers.get("location")
            if not (resp.is_redirect and location):
                break
            try:
                current = urljoin(str(resp.url), location)
            except ValueError as err:
                raise FeedUrlInvalid() from err
            await _require_public_https(current)
        else:
            raise FeedCheckFailed("too many redirects")

    if not resp.is_success:
        raise FeedCheckFailed(f"HTTP {resp.status_code}")
    return resp.content


# --- Reads ------------------------------------------------------------------------------------


def _with_story_count() -> Select[tuple[Feed, int]]:
    count = (select(func.count(Story.id)).where(Story.feed_id == Feed.id).scalar_subquery()).label(
        "story_count"
    )
    return select(Feed, count)


async def list_feeds(session: AsyncSession) -> list[tuple[Feed, int]]:
    """Every feed with its story count, ordered by name."""
    rows = await session.execute(_with_story_count().order_by(Feed.name))
    return [(feed, count) for feed, count in rows.tuples().all()]


async def get_feed_with_count(session: AsyncSession, feed_id: UUID) -> tuple[Feed, int]:
    row = (
        await session.execute(
            _with_story_count().where(Feed.id == feed_id),
            execution_options={"populate_existing": True},
        )
    ).first()
    if row is None:
        raise FeedNotFound()
    return row[0], row[1]


# --- Writes -----------------------------------------------------------------------------------


async def _require_unique(
    session: AsyncSession, *, name: str | None, url: str | None, exclude: UUID | None = None
) -> None:
    for column, value, error in (
        (Feed.name, name, FeedNameTaken),
        (Feed.url, url, FeedUrlTaken),
    ):
        if value is None:
            continue
        query = select(Feed.id).where(column == value)
        if exclude is not None:
            query = query.where(Feed.id != exclude)
        if (await session.execute(query)).first() is not None:
            raise error()


async def _flush(session: AsyncSession) -> None:
    """Flush, turning a lost race on a unique constraint into the code the pre-check would
    have raised."""
    try:
        await session.flush()
    except IntegrityError as err:
        message = str(err.orig)
        if "uq_feed_name" in message:
            raise FeedNameTaken() from err
        if "uq_feed_url" in message:
            raise FeedUrlTaken() from err
        raise


async def create_feed(session: AsyncSession, *, name: str, url: str) -> Feed:
    """Add an enabled feed after its URL passes the check. `name` arrives trimmed and
    length-checked by the request model; `url` arrives trimmed. The cheap refusals (scheme,
    duplicates) come before the fetch."""
    _require_https(url)
    await _require_unique(session, name=name, url=url)
    await check_feed_url(url)
    feed = Feed(name=name, url=url, enabled=True)
    session.add(feed)
    await _flush(session)
    return feed


async def update_feed(
    session: AsyncSession,
    feed_id: UUID,
    *,
    name: str | None = None,
    url: str | None = None,
    enabled: bool | None = None,
) -> Feed:
    """Apply whichever of `name`, `url`, `enabled` are given. Only a changed URL is checked
    (AF-8); a rename also rewrites `story.source` on the feed's stories, in the caller's
    transaction (AF-10)."""
    feed = await session.get(Feed, feed_id, populate_existing=True)
    if feed is None:
        raise FeedNotFound()

    new_name = name if name is not None and name != feed.name else None
    new_url = url if url is not None and url != feed.url else None

    if new_url is not None:
        _require_https(new_url)
    await _require_unique(session, name=new_name, url=new_url, exclude=feed.id)
    if new_url is not None:
        await check_feed_url(new_url)

    changed = False
    if new_name is not None:
        feed.name = new_name
        # Flush the name first, so a name taken by a concurrent request since the pre-check
        # surfaces here as `feed_name_taken` rather than from the story update's autoflush.
        await _flush(session)
        await session.execute(update(Story).where(Story.feed_id == feed.id).values(source=new_name))
        changed = True
    if new_url is not None:
        feed.url = new_url
        changed = True
    if enabled is not None and enabled != feed.enabled:
        feed.enabled = enabled
        changed = True
    if changed:
        feed.updated_at = datetime.now(UTC)
        await _flush(session)
    return feed


async def delete_feed(session: AsyncSession, feed_id: UUID) -> None:
    """Delete a feed no story points at (AF-7). The FK's `RESTRICT` is the backstop for a
    story landing between the check and the delete."""
    if await session.get(Feed, feed_id) is None:
        raise FeedNotFound()
    if (await session.execute(select(exists().where(Story.feed_id == feed_id)))).scalar():
        raise FeedHasStories()
    try:
        await session.execute(delete(Feed).where(Feed.id == feed_id))
    except IntegrityError as err:
        raise FeedHasStories() from err
