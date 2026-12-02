"""Session + is_admin + CSRF protected endpoints for managing the trade feeds the feeds run
fetches (ADR-0032, AF-6 to AF-10): list, add, edit, enable/disable and delete-if-empty. The
backend for the admin Feeds page.

Saving a URL fetches it first (AF-8): a URL that is not a public `https` feed with at least one
entry is refused, so a dead or bot-blocked feed cannot be saved to fail quietly on every run.
The service does the work and raises coded errors; this router maps them to statuses and owns
the commit."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.deps import get_session, require_csrf, require_current_admin
from upmovies.news import feed_service
from upmovies.news.models import Feed

router = APIRouter(
    prefix="/admin/feeds",
    tags=["admin"],
    dependencies=[Depends(require_current_admin)],
)

FeedName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
FeedUrl = Annotated[str, StringConstraints(strip_whitespace=True)]

_STATUS: dict[type[feed_service.FeedError], int] = {
    feed_service.FeedNotFound: status.HTTP_404_NOT_FOUND,
    feed_service.FeedNameTaken: status.HTTP_409_CONFLICT,
    feed_service.FeedUrlTaken: status.HTTP_409_CONFLICT,
    feed_service.FeedHasStories: status.HTTP_409_CONFLICT,
    feed_service.FeedUrlInvalid: status.HTTP_422_UNPROCESSABLE_CONTENT,
    feed_service.FeedCheckFailed: status.HTTP_422_UNPROCESSABLE_CONTENT,
}


class FeedOut(BaseModel):
    id: UUID
    name: str
    url: str
    enabled: bool
    last_fetched_at: datetime | None
    last_fetch_status: str | None
    last_fetch_error: str | None
    last_succeeded_at: datetime | None
    story_count: int
    created_at: datetime
    updated_at: datetime


class FeedCreateBody(BaseModel):
    name: FeedName
    url: FeedUrl


class FeedUpdateBody(BaseModel):
    name: FeedName | None = None
    url: FeedUrl | None = None
    enabled: bool | None = None


def _to_out(feed: Feed, story_count: int) -> FeedOut:
    return FeedOut(
        id=feed.id,
        name=feed.name,
        url=feed.url,
        enabled=feed.enabled,
        last_fetched_at=feed.last_fetched_at,
        last_fetch_status=feed.last_fetch_status,
        last_fetch_error=feed.last_fetch_error,
        last_succeeded_at=feed.last_succeeded_at,
        story_count=story_count,
        created_at=feed.created_at,
        updated_at=feed.updated_at,
    )


def _http_error(err: feed_service.FeedError) -> HTTPException:
    detail: str | dict[str, str] = err.code
    if isinstance(err, feed_service.FeedCheckFailed):
        detail = {"code": err.code, "reason": err.reason}
    return HTTPException(status_code=_STATUS[type(err)], detail=detail)


@router.get("", response_model=list[FeedOut])
async def list_feeds(db: AsyncSession = Depends(get_session)) -> list[FeedOut]:
    return [_to_out(feed, count) for feed, count in await feed_service.list_feeds(db)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=FeedOut,
    dependencies=[Depends(require_csrf)],
)
async def create_feed(body: FeedCreateBody, db: AsyncSession = Depends(get_session)) -> FeedOut:
    try:
        feed = await feed_service.create_feed(db, name=body.name, url=body.url)
    except feed_service.FeedError as err:
        raise _http_error(err) from err
    await db.commit()
    return _to_out(*await feed_service.get_feed_with_count(db, feed.id))


@router.patch("/{feed_id}", response_model=FeedOut, dependencies=[Depends(require_csrf)])
async def update_feed(
    feed_id: UUID, body: FeedUpdateBody, db: AsyncSession = Depends(get_session)
) -> FeedOut:
    try:
        await feed_service.update_feed(
            db, feed_id, name=body.name, url=body.url, enabled=body.enabled
        )
    except feed_service.FeedError as err:
        raise _http_error(err) from err
    await db.commit()
    return _to_out(*await feed_service.get_feed_with_count(db, feed_id))


@router.delete(
    "/{feed_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def delete_feed(feed_id: UUID, db: AsyncSession = Depends(get_session)) -> Response:
    try:
        await feed_service.delete_feed(db, feed_id)
    except feed_service.FeedError as err:
        raise _http_error(err) from err
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
