"""`/me/follows`: the follow graph's CRUD (D-10), open to every signed-in account (FT-2).

A free account follows up to the follow limit and an entitled one without it, so no route here
carries the entitlement gate: `follow_service.follow` is where the two differ (FT-3). Making a
follow needs a verified address, for every account (FT-4), and so does changing which are
live, so `POST` and `PUT …/live` carry `require_verified()`; reading and unfollowing do not.
Cookie session plus CSRF on the writes, like `/me` next door.

A free account that holds more than the limit keeps every follow, and the rest are dormant
(FT-5): the list says which, and *Make live* (`PUT …/live`) is how the reader trades one for
another without unfollowing anything (FT-7)."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import (
    FollowCreateRequest,
    FollowEntityType,
    FollowKeyOut,
    FollowListResponse,
    FollowOut,
    headline_release_out,
    normalise_entity_id,
)
from upmovies.app.errors import FollowLimitReached, NotFound
from upmovies.app.models import Follow, User
from upmovies.app.repos.follow_repo import EntityLabel
from upmovies.app.services import follow_service
from upmovies.app.verification import require_verified
from upmovies.catalog.headline_release import HeadlineRelease
from upmovies.config import Settings, get_settings
from upmovies.deps import get_current_user, get_session, require_csrf

verified = require_verified()

# Authentication at the router, so a route added later cannot forget it and a caller without
# a session is told 401 before any route-level check speaks.
router = APIRouter(prefix="/me/follows", tags=["me"], dependencies=[Depends(get_current_user)])


def _to_out(
    follow: Follow,
    label: EntityLabel | None,
    headline: HeadlineRelease | None,
    last_activity: datetime | None,
    live: bool,
) -> FollowOut:
    """`label` is `None` for a follow the catalog cannot resolve; the row is still returned, with
    nulls, because nothing here deletes user graph rows (D-40).

    `headline`, `last_activity` and `live` have no defaults: every route that builds a
    `FollowOut` has to say what it did about each, so a row cannot quietly come back null from
    one route and filled from another (EF-14, EF-15). The list route batches all three; the
    single-row routes go through `_one`."""
    return FollowOut(
        entity_type=follow.entity_type,
        entity_id=follow.entity_id,
        name=None if label is None else label.name,
        image_path=None if label is None else label.image_path,
        headline_release=headline_release_out(headline),
        source=follow.source,
        created_at=follow.created_at,
        last_activity_at=last_activity,
        live=live,
        live_at=follow.live_at,
    )


async def _one(
    db: AsyncSession, follow: Follow, label: EntityLabel | None, settings: Settings
) -> FollowOut:
    """A single follow as the list route would answer it, for the routes that answer one row:
    the client reconciles its cached list from these, so each field is read from the builder
    the list batches (`follow_service.headline_for`, `last_activity_for`, `is_live`)."""
    limit = settings.free_follow_limit
    return _to_out(
        follow,
        label,
        await follow_service.headline_for(db, follow),
        await follow_service.last_activity_for(db, follow, free_follow_limit=limit),
        await follow_service.is_live(db, follow, free_follow_limit=limit),
    )


@router.get("", response_model=FollowListResponse)
async def list_follows(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FollowListResponse:
    """Every follow the user has, in one unpaginated response (EF-15). **Unpaginated by
    decision, not oversight — NEU-1451.** Read this before adding a pass or paging it.

    The follows page is one flat list with type chips, three sorts and a client-side name
    filter, and every follow button in the app (`useIsFollowing`, `useFollow`) answers "do I
    follow X?" by scanning this whole cached list. Paging the route therefore costs a keys view
    and a rewrite of the buttons' optimistic update, cross-repo — not just a `limit`.

    The cost is five linear passes over the list — the follow rows, the entity labels,
    `catalog.headline_release` for the title rows, `last_activity_at` over `news.event`, and
    the keys of the live follows (NEU-3478) — plus the DTO build and JSON. Measured 2026-09-23
    after NEU-1440, all title follows, two published cards per film, warm, median of 3:

        follows   service   DTO+JSON   payload   gzipped
          1,000    113 ms       9 ms   0.32 MB         —
          5,000    348 ms      62 ms   1.58 MB   0.19 MB
         10,000    694 ms     110 ms   3.17 MB         —

    `last_activity_at` is the largest pass and the one that grows with the event table rather
    than the follow count (326 ms of 803 at 10,000 follows with ten cards per film).

    The fifth pass, which marks each row `live` and finds `next_dormant`, was added with the
    list left unpaginated (NEU-3478) and measured 2027-01-01 on another machine, so its
    numbers stand beside the table and not in it: 3, 12 and 20 ms at 1,000, 5,000 and 10,000
    follows, every one of them live. It reads one account's follow rows, and the account's own
    row for the limit, and nothing else. The
    two fields it adds to each row take the payload to 0.37, 1.84 and 3.69 MB, and 0.19 MB
    gzipped at 5,000, as before.

    10,000 is not reachable: EF-21 lets an import follow only in-window films (`confirm` writes
    `selectable_film_ids` alone), the whole catalog holds about 9,500 of those, and nothing
    bulk-writes entity follows. A heavy importer lands in the hundreds to low thousands. So:
    `GZipMiddleware` (`main.py`) carries the payload, and past
    `follow_service.FOLLOWS_WARN_THRESHOLD` (2,000) the service logs a WARNING per request.

    **Reopen the paging design** — server-side `limit`/cursor with `types`, `q` and `sort`,
    plus a keys view for the buttons, via `upmovies/pagination.py` — if a writer can create
    follows outside the alert window, that warning fires in production, or a sixth pass is
    proposed. Re-take the numbers with `scripts/bench_follows.py`; the full reasoning is
    `docs/specs/NEU-1451-follows-list-ceiling.md`."""
    listed = await follow_service.list_follows(
        db, user=user, free_follow_limit=settings.free_follow_limit
    )
    return FollowListResponse(
        items=[
            _to_out(r.follow, r.label, r.headline, r.last_activity, r.live) for r in listed.rows
        ],
        limit=listed.limit,
        next_dormant=(
            None
            if listed.next_dormant is None
            else FollowKeyOut(entity_type=listed.next_dormant[0], entity_id=listed.next_dormant[1])
        ),
    )


@router.post(
    "",
    response_model=FollowOut,
    status_code=status.HTTP_201_CREATED,
    # Verification before the CSRF check, as `POST /me/onboarding/complete` orders its gate.
    dependencies=[Depends(verified), Depends(require_csrf)],
)
async def create_follow(
    payload: FollowCreateRequest,
    response: Response,
    user: User = Depends(verified),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FollowOut:
    """Follow an entity. 201 with the new row, or 200 with the existing one: a follow button
    that is clicked twice should not fail the second time, and the caller can tell which.

    A `coverage` in the body is ignored rather than refused (EF-1) — `FollowCreateRequest`
    never declares it, so the 422 D-1414.6 raised here is gone with the tier it guarded.

    Two refusals, both 403 with the reason in `detail`, which is what the site opens its
    prompts from. `verification_required` for an account whose address is not verified,
    entitled or not (FT-4). `follow_limit_reached` for a free account that holds the follow
    limit already and asks for a follow it does not have (FT-3); the existing-row 200 above
    is answered at any count."""
    try:
        follow, label, created = await follow_service.follow(
            db,
            user=user,
            entity_type=payload.entity_type,
            entity_id=payload.entity_id,
            free_follow_limit=settings.free_follow_limit,
        )
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="entity_not_found"
        ) from None
    except FollowLimitReached:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="follow_limit_reached"
        ) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return await _one(db, follow, label, settings)


@router.patch(
    "/{entity_type}/{entity_id}",
    response_model=FollowOut,
    dependencies=[Depends(require_csrf)],
)
async def update_follow(
    entity_type: FollowEntityType,
    entity_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FollowOut:
    """**A no-op that answers 200 with the follow unchanged** (EF-1).

    A binary follow has nothing left to PATCH: `coverage` was its only mutable field. The route
    survives its own purpose for the length of the M2→M3 gap because the live frontend still
    sends this request (`updateFollowCoverage`, NEU-1415), and a 404 or a 405 would surface as
    an error toast on a control the user is about to lose anyway. The M3 frontend ticket
    deletes the caller; this route goes with it.

    Still 404s for a follow that does not exist, and still validates the id: answering 200 for
    a row that is not there would be the one lie worse than doing nothing."""
    try:
        canonical = normalise_entity_id(entity_type, entity_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_entity_id"
        ) from None
    try:
        follow, label = await follow_service.get_follow(
            db, user=user, entity_type=entity_type, entity_id=canonical
        )
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="follow_not_found"
        ) from None
    return await _one(db, follow, label, settings)


@router.put(
    "/{entity_type}/{entity_id}/live",
    response_model=FollowOut,
    # Verification before the CSRF check, as `POST` above orders its gate.
    dependencies=[Depends(verified), Depends(require_csrf)],
)
async def make_follow_live(
    entity_type: FollowEntityType,
    entity_id: str,
    user: User = Depends(verified),
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> FollowOut:
    """*Make live* (FT-7): set the follow's `live_at` to now and answer the follow.

    On a free account that holds more than the follow limit this is the swap: the follow
    becomes live and the one that had been live longest goes dormant, which is the follow
    `GET /me/follows` named as `next_dormant` beforehand. One rule and no picker, so any set
    of live follows is reached in at most the limit's number of presses. Nothing is destroyed
    and nothing but the one timestamp is written.

    `PUT` because it is idempotent in what the reader sees: a second press leaves the same
    follows live. For an entitled account it moves the timestamp and changes nothing visible.

    `404 follow_not_found` for a follow the account does not hold, and `403
    verification_required` for an account whose address is not verified, entitled or not
    (FT-4)."""
    try:
        canonical = normalise_entity_id(entity_type, entity_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_entity_id"
        ) from None
    try:
        follow, label = await follow_service.make_live(
            db, user=user, entity_type=entity_type, entity_id=canonical
        )
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="follow_not_found"
        ) from None
    return await _one(db, follow, label, settings)


@router.delete(
    "/{entity_type}/{entity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def delete_follow(
    entity_type: FollowEntityType,
    entity_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_session),
) -> Response:
    try:
        canonical = normalise_entity_id(entity_type, entity_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="invalid_entity_id"
        ) from None
    try:
        await follow_service.unfollow(db, user=user, entity_type=entity_type, entity_id=canonical)
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="follow_not_found"
        ) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
