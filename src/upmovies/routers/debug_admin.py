"""Machine-facing debug routes under /admin/debug, gated by the `ADMIN_TOKEN` bearer like
`ingest_admin`, so `curl` can reach them without a session.

POST /raise-test-error — the `upmovies.debug.raise-test-error` trigger (NEU-1590). Raises on
purpose so the runbook can prove the whole error path end to end: SDK -> Bugsink -> Discord
`#alerts` (NEU-1597). The exception is left unhandled: the Sentry FastAPI integration reports what
escapes a route, so catching it here would test a path production errors never take.

GET /cursor — describes a keyset cursor (`upmovies.pagination`): the sort key and row id a page
resumes after, and the sort key's age. For reading a `next_cursor` out of a client's request log
when a page looks stuck or skips rows.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from upmovies.deps import require_admin
from upmovies.pagination import InvalidCursor, decode_cursor

router = APIRouter(prefix="/admin/debug", tags=["admin"], dependencies=[Depends(require_admin)])


class TelemetryTestError(RuntimeError):
    """Its own type, so Bugsink groups every trigger into one issue that no real failure can be
    mistaken for."""


@router.post("/raise-test-error")
async def raise_test_error() -> None:
    raise TelemetryTestError("upmovies.debug.raise-test-error: deliberate test error (NEU-1590)")


class CursorDescription(BaseModel):
    sort_key: datetime
    row_id: UUID
    age_seconds: float


@router.get("/cursor")
async def describe_cursor(cursor: str) -> CursorDescription:
    """What a keyset cursor points at: the row a page resumes after, and how old its sort key is."""
    try:
        sort_key, row_id = decode_cursor(cursor)
    except InvalidCursor as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="invalid_cursor"
        ) from exc
    age = datetime.now(UTC) - sort_key
    return CursorDescription(sort_key=sort_key, row_id=row_id, age_seconds=age.total_seconds())
