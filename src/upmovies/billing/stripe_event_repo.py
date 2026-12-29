"""Stripe events already handled. Repo: pure DB I/O, no commits, no business rules."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.billing.models import StripeEvent


async def record(db: AsyncSession, *, event_id: str, event_type: str) -> bool:
    """Store the event's ID, or return False when it is stored already.

    Two deliveries of one event at once: the second waits here for the first's transaction,
    then sees its row if it committed, or takes the event if it rolled back."""
    inserted = await db.scalar(
        insert(StripeEvent)
        .values(id=event_id, type=event_type)
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(StripeEvent.id)
    )
    return inserted is not None
