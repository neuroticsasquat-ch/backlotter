"""Session + is_admin + CSRF protected endpoints for reading and deleting waitlist entries from
the admin UI (WL-20), and for sending them the launch notice (SB-17).

Human-facing, so `require_current_admin` (session cookie + `is_admin`) on the router and
`require_csrf` on the write, as `/admin/invites` and `/admin/users` have. No bearer
`ADMIN_TOKEN` path, for the reason `invites_admin.py` gives.

Before any launch mail exists, a visitor who wants off the list writes to the privacy inbox and
an admin deletes the entry here (WL-14). There is no route to mint an invite for an entry: the
page calls `POST /admin/invites` with the entry's address as `email_hint`, and each row's
`outstanding_invite_code` is what stops it minting twice (WL-21)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import LaunchNoticeOut, WaitlistEntryOut, WaitlistEntryPage
from upmovies.app.errors import NotFound
from upmovies.app.models import User
from upmovies.app.services import launch_notice_service, waitlist_service
from upmovies.config import Settings, get_settings
from upmovies.deps import (
    get_mailer,
    get_session,
    require_billing_enabled,
    require_csrf,
    require_current_admin,
)
from upmovies.mail import Mailer

router = APIRouter(
    prefix="/admin/waitlist",
    tags=["admin"],
    dependencies=[Depends(require_current_admin)],
)


@router.get("", response_model=WaitlistEntryPage)
async def list_waitlist(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_session),
) -> WaitlistEntryPage:
    """Entries, newest first, with the number of entries on the whole list, and how many of those
    have not been sent the launch notice."""
    rows, total, unsent = await waitlist_service.list_entries(db, limit=limit, offset=offset)
    return WaitlistEntryPage(
        total=total,
        launch_notice_unsent=unsent,
        items=[
            WaitlistEntryOut(
                id=row.id,
                email=row.email,
                user_id=row.user_id,
                joined_at=row.created_at,
                outstanding_invite_code=row.outstanding_invite_code,
                launch_notice_sent_at=row.launch_notice_sent_at,
            )
            for row in rows
        ],
    )


@router.post(
    "/launch-notice",
    response_model=LaunchNoticeOut,
    dependencies=[Depends(require_billing_enabled), Depends(require_csrf)],
)
async def send_launch_notice(
    db: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    mailer: Mailer = Depends(get_mailer),
    admin: User = Depends(require_current_admin),
) -> LaunchNoticeOut:
    """Mail every entry not yet mailed that subscriptions are open. Pressing it again mails only
    those the last press did not.

    `404 billing_disabled` while they are not: the mail links `/subscribe`, which is a 404 then,
    and it cannot be recalled."""
    result = await launch_notice_service.send_launch_notices(
        db, mailer=mailer, settings=settings, sent_by=admin.id
    )
    return LaunchNoticeOut(sent=result.sent, skipped=result.skipped, failed=result.failed)


@router.delete(
    "/{entry_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
async def delete_waitlist_entry(
    entry_id: UUID,
    db: AsyncSession = Depends(get_session),
    admin: User = Depends(require_current_admin),
) -> Response:
    """Delete one entry, bare or held. A held entry's account is left as it is."""
    try:
        await waitlist_service.remove_by_id(db, entry_id=entry_id, removed_by=admin)
    except NotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="waitlist_entry_not_found"
        ) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
