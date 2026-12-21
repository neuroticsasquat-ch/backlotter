"""Correct the cast updates that reported a billing move as joining or leaving (NEU-3078).

One-off data repair, not a migration: it edits rows rather than schema, it is only meaningful
against production, and Alembic running it on every environment would be wrong.

## What happened

The credit history records a cast credit only while the person is billed in the top five, so
a slip from fifth to sixth is logged `removed` and a rise from sixth to fifth `added`. The
sweep published both: "X is no longer listed in the cast" about somebody still in it, and "X
is now listed in the cast" about somebody there all along. The fix (D-3078.2, D-3078.5) stops
new ones; this corrects what was published (D-3078.8).

## What it corrects, in this order

1. **Departures.** A name on a catalog `cast_removed` card is false when the person's current
   cast credit on the film was created before the card's `occurred_at`. Somebody who left and
   came back has a newer credit, so their departure stands.
2. **Castings.** A name on a catalog `casting` card is false under the sweep's own rise test
   (`is_billing_rise`), judged as the sweep would have judged it: a name the corrections
   already took off an earlier card does not count as carded before. A casting is false too
   when it only stood because a false departure came before it: with the departure gone the
   person's latest card is a casting, and the sweep never publishes a second.

A card whose every name is false is deleted. A card with some false names is trimmed: they
come off `subject_key`, the summary is rendered again with the live template (an LLM-written
or admin-edited summary is left alone, as `write_deterministic_summary` does), and a trimmed
casting is dated by the names that remain unless that date is taken by another card.

A departure superseded casting cards (D-2). Those are set back to `published` before the
departure is deleted, because the foreign key only clears `superseded_by`, not the status. A
trimmed departure restores only the cards that name nobody who did leave.

A card with a story attached is left alone: the story is evidence of its own.

The change rows stay (D-3078.1): the deployed sweep will not publish them again.

## The audit

Printed before anything is changed, because the `app.notification` rows cascade with their
events: per card, the film, type, date, the names it keeps and drops, the cards it restores,
and the digest rows it earned (by user id, not address: the output is pasted on the ticket).

Run it in the container once the worker runs the fix, dry first:

    python scripts/prune_billing_move_cards.py            # report only
    python scripts/prune_billing_move_cards.py --apply    # correct
"""

import argparse
import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.models import Notification
from upmovies.catalog.credit_ids import cast_joined_at
from upmovies.catalog.models import Film, FilmCreditChange, Person
from upmovies.db import SessionLocal
from upmovies.ingest.sweep.credit_events import CASTING_EVENT_TYPE, is_billing_rise
from upmovies.ingest.tmdb.credit_history import CREDIT_ADDED, CREDIT_REMOVED
from upmovies.news.catalog_events import CAST_REMOVED_EVENT_TYPE
from upmovies.news.models import Event, EventStory, EventSummary
from upmovies.news.subject_key import normalize_name
from upmovies.synthesize.deterministic import (
    CreditAttached,
    CreditDetached,
    CreditsAttached,
    CreditsDetached,
    write_deterministic_summary,
)

log = logging.getLogger("prune_billing_move_cards")


@dataclass
class Correction:
    event_id: UUID
    film_id: UUID
    title: str
    event_type: str
    occurred_at: datetime
    kept: list[str]
    """The names that stay, in the card's order; empty when the card is deleted."""
    dropped: list[str]
    display: dict[str, str]
    """Each kept name's display form, for the summary rendered again."""
    new_occurred_at: datetime | None = None
    """A trimmed casting's new date, when it moves."""
    restored: list[UUID] = field(default_factory=list)
    notifications: list[tuple[UUID, str, datetime | None]] = field(default_factory=list)

    @property
    def deletes(self) -> bool:
        return not self.kept


@dataclass(frozen=True)
class _Card:
    id: UUID
    film_id: UUID
    title: str
    event_type: str
    occurred_at: datetime
    subject_key: list[str]
    observed_at: datetime | None


@dataclass(frozen=True)
class _Row:
    person_id: int
    name: str
    changed_at: datetime


async def _cards(session: AsyncSession, event_type: str) -> list[_Card]:
    """The catalog cards of `event_type` with no story attached, oldest first."""
    has_story = exists().where(EventStory.event_id == Event.id)
    rows = await session.execute(
        select(
            Event.id,
            Event.film_id,
            Film.title,
            Event.event_type,
            Event.occurred_at,
            Event.subject_key,
            Film.credits_observed_at,
        )
        .join(Film, Film.id == Event.film_id)
        .where(
            Event.event_type == event_type,
            Event.provenance == "catalog",
            Event.subject_key.isnot(None),
            ~has_story,
        )
        .order_by(Event.occurred_at, Event.created_at)
    )
    return [_Card(*row) for row in rows]


async def _rows(
    session: AsyncSession, card: _Card, *, change: str, exact: bool
) -> dict[str, _Row]:
    """The card's cast change rows by normalized name: at its `occurred_at` (`exact`), or the
    latest at or before it."""
    when = (
        FilmCreditChange.changed_at == card.occurred_at
        if exact
        else FilmCreditChange.changed_at <= card.occurred_at
    )
    rows = await session.execute(
        select(FilmCreditChange.person_id, Person.name, FilmCreditChange.changed_at)
        .join(Person, Person.id == FilmCreditChange.person_id)
        .where(
            FilmCreditChange.film_id == card.film_id,
            FilmCreditChange.credit_type == "cast",
            FilmCreditChange.change == change,
            when,
        )
        .order_by(FilmCreditChange.changed_at)
    )
    by_name: dict[str, _Row] = {}
    for person_id, name, changed_at in rows:
        by_name[normalize_name(name)] = _Row(person_id, name, changed_at)
    return by_name


async def _restorable(session: AsyncSession, card: _Card, kept: list[str]) -> list[UUID]:
    """The cards this departure superseded that name nobody it keeps."""
    rows = await session.execute(
        select(Event.id, Event.subject_key).where(Event.superseded_by == card.id)
    )
    return [event_id for event_id, names in rows if not set(names or []) & set(kept)]


async def _departures(session: AsyncSession) -> list[Correction]:
    corrections: list[Correction] = []
    for card in await _cards(session, CAST_REMOVED_EVENT_TYPE):
        rows = await _rows(session, card, change=CREDIT_REMOVED, exact=True)
        named = {n: rows[n] for n in card.subject_key if n in rows}
        joined = await cast_joined_at(
            session, film_id=card.film_id, person_ids={r.person_id for r in named.values()}
        )
        dropped = [
            n
            for n, r in named.items()
            if (j := joined.get(r.person_id)) is not None and j < card.occurred_at
        ]
        if not dropped:
            continue
        kept = [n for n in card.subject_key if n not in dropped]
        corrections.append(
            Correction(
                event_id=card.id,
                film_id=card.film_id,
                title=card.title,
                event_type=card.event_type,
                occurred_at=card.occurred_at,
                kept=kept,
                dropped=dropped,
                display={n: named[n].name for n in kept if n in named},
                restored=await _restorable(session, card, kept),
            )
        )
    return corrections


async def _earlier_cards(
    session: AsyncSession, card: _Card, name: str, taken_off: dict[UUID, set[str]]
) -> tuple[str | None, str | None]:
    """The person's latest card of the pair before `card`, by type: as published, and as it
    stands once the corrections take their names off."""
    rows = await session.execute(
        select(Event.id, Event.event_type)
        .where(
            Event.film_id == card.film_id,
            Event.event_type.in_((CASTING_EVENT_TYPE, CAST_REMOVED_EVENT_TYPE)),
            Event.subject_key.any(name),  # pyright: ignore[reportArgumentType]
            Event.occurred_at < card.occurred_at,
        )
        .order_by(Event.occurred_at.desc(), Event.created_at.desc())
    )
    latest: list[tuple[UUID, str]] = [(event_id, event_type) for event_id, event_type in rows]
    published = latest[0][1] if latest else None
    corrected = next(
        (t for event_id, t in latest if name not in taken_off.get(event_id, set())), None
    )
    return published, corrected


async def _false_casting(
    session: AsyncSession,
    card: _Card,
    name: str,
    row: _Row,
    joined_at: datetime | None,
    taken_off: dict[UUID, set[str]],
) -> bool:
    """A billing move under the sweep's rise test, judged against the corrected history. Or a
    casting that only stood because a false departure came before it: with the departure gone,
    the person's latest card is a casting again, and removal-aware suppression would never
    have published a second one."""
    published, corrected = await _earlier_cards(session, card, name, taken_off)
    if corrected == CASTING_EVENT_TYPE:
        return published != CASTING_EVENT_TYPE
    return is_billing_rise(
        carded_before=corrected is not None,
        changed_at=row.changed_at,
        observed_at=card.observed_at,
        joined_at=joined_at,
    )


async def _castings(session: AsyncSession, taken_off: dict[UUID, set[str]]) -> list[Correction]:
    corrections: list[Correction] = []
    # Dates this run gives trimmed cards, so two of them never land on one date.
    redates: set[tuple[UUID, datetime]] = set()
    for card in await _cards(session, CASTING_EVENT_TYPE):
        rows = await _rows(session, card, change=CREDIT_ADDED, exact=False)
        named = {n: rows[n] for n in card.subject_key if n in rows}
        joined = await cast_joined_at(
            session, film_id=card.film_id, person_ids={r.person_id for r in named.values()}
        )
        dropped = [
            n
            for n, r in named.items()
            if await _false_casting(session, card, n, r, joined.get(r.person_id), taken_off)
        ]
        if not dropped:
            continue
        taken_off[card.id] = set(dropped)
        kept = [n for n in card.subject_key if n not in dropped]
        correction = Correction(
            event_id=card.id,
            film_id=card.film_id,
            title=card.title,
            event_type=card.event_type,
            occurred_at=card.occurred_at,
            kept=kept,
            dropped=dropped,
            display={n: named[n].name for n in kept if n in named},
        )
        if kept and all(n in named for n in kept):
            redated = max(named[n].changed_at for n in kept)
            if (
                redated != card.occurred_at
                and (card.film_id, redated) not in redates
                and not await _date_taken(session, card, redated)
            ):
                correction.new_occurred_at = redated
                redates.add((card.film_id, redated))
        corrections.append(correction)
    return corrections


async def _date_taken(session: AsyncSession, card: _Card, when: datetime) -> bool:
    """Whether another catalog card holds `when` under `uq_event_catalog_change`."""
    taken = exists().where(
        Event.film_id == card.film_id,
        Event.event_type == card.event_type,
        Event.provenance == "catalog",
        Event.occurred_at == when,
        Event.id != card.id,
    )
    return bool((await session.execute(select(taken))).scalar())


async def _audit(session: AsyncSession, corrections: list[Correction]) -> None:
    """Each card's digest rows. Read before any change: they cascade with the events."""
    for c in corrections:
        c.notifications = [
            (user_id, status, sent_at)
            for user_id, status, sent_at in (
                await session.execute(
                    select(Notification.user_id, Notification.status, Notification.sent_at)
                    .where(Notification.event_id == c.event_id)
                    .order_by(Notification.user_id)
                )
            ).all()
        ]


async def _apply(session: AsyncSession, c: Correction) -> None:
    if c.restored:
        for card in (
            (await session.execute(select(Event).where(Event.id.in_(c.restored)))).scalars().all()
        ):
            card.status = "published"
            card.superseded_by = None
        await session.flush()
    if c.deletes:
        await session.execute(delete(EventStory).where(EventStory.event_id == c.event_id))
        await session.execute(delete(EventSummary).where(EventSummary.event_id == c.event_id))
        await session.execute(delete(Event).where(Event.id == c.event_id))
        return
    event = await session.get(Event, c.event_id)
    assert event is not None
    event.subject_key = c.kept
    if c.new_occurred_at is not None:
        event.occurred_at = c.new_occurred_at
    await session.flush()
    if len(c.display) == len(c.kept):
        change = (
            CreditsDetached(
                credits=tuple(CreditDetached(role="cast", name=c.display[n]) for n in c.kept)
            )
            if c.event_type == CAST_REMOVED_EVENT_TYPE
            else CreditsAttached(
                credits=tuple(CreditAttached(role="cast", name=c.display[n]) for n in c.kept)
            )
        )
        await write_deterministic_summary(
            session, event_id=event.id, change=change, source_updated_at=event.updated_at
        )
    else:
        log.warning("kept a summary: %s names somebody with no change row", c.event_id)


async def prune(session: AsyncSession, *, apply: bool) -> list[Correction]:
    """Select, audit and, with `apply`, correct the cards. Departures first, so a casting
    judged after them reads the corrected history."""
    corrections = await _departures(session)
    taken_off = {c.event_id: set(c.dropped) for c in corrections}
    corrections += await _castings(session, taken_off)
    await _audit(session, corrections)
    if apply:
        for c in corrections:
            await _apply(session, c)
        await session.commit()
    return corrections


def _report(corrections: list[Correction]) -> None:
    for event_type in (CAST_REMOVED_EVENT_TYPE, CASTING_EVENT_TYPE):
        of_type = [c for c in corrections if c.event_type == event_type]
        log.info(
            "%s: %d to delete, %d to trim",
            event_type,
            sum(c.deletes for c in of_type),
            sum(not c.deletes for c in of_type),
        )
    for c in corrections:
        log.info(
            "  %-40s %-12s %s  %s  drop %s  keep %s",
            c.title[:40],
            c.event_type,
            c.occurred_at.isoformat(),
            "delete" if c.deletes else "trim",
            ", ".join(c.dropped),
            ", ".join(c.kept) or "-",
        )
        if c.new_occurred_at is not None:
            log.info("      redate  %s", c.new_occurred_at.isoformat())
        for event_id in c.restored:
            log.info("      restore %s", event_id)
        for user_id, status, sent_at in c.notifications:
            log.info(
                "      digest  %-35s %-8s %s",
                user_id,
                status,
                sent_at.isoformat() if sent_at else "-",
            )


async def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="actually correct (default is report only)"
    )
    args = parser.parse_args(argv)

    async with SessionLocal() as session:
        # The audit is printed from a dry pass first, whatever the flag: the notification rows
        # it reads cascade with the events.
        _report(await prune(session, apply=False))
        if args.apply:
            corrections = await prune(session, apply=True)
            log.info("corrected %d cards", len(corrections))
        else:
            log.info("dry run — nothing changed; re-run with --apply")


if __name__ == "__main__":
    asyncio.run(main())
