"""The sweep's studio phase: turn production-company attachments and detachments into events
(EF-5, NEU-1433).

`catalog.film_production_company` is delete-and-rebuilt on every ingest, so
`ingest.tmdb.company_history` had to build the history this phase reads — the same debt the
credit half paid in NEU-1082. What it buys is the whole of what a studio follow delivers
(EF-3): a follower of Legendary hears that Legendary joined a film, and nothing else about
that film.

Deliberately built to `ingest.sweep.credit_events`' shape, one phase rather than two, and the
differences from it are all consequences of one fact: **a company attachment and a company
detachment are the same kind of observation read with opposite signs**, where a credit
attachment and a credit detachment are not.

- **Both directions quarantine** (D-3, `SWEEP_CREDIT_QUARANTINE_HOURS`). An `added` row cards
  only once the window is fully observed *and* the company is still on the film; a `removed`
  row only once the window is observed *and* the company is still gone. The credit half needed
  a separate forward-dwell gate for removals (NEU-1205) because its removals never went
  through quarantine at all; here the absence check *is* the flap gate, and one setting covers
  both signs — with one more step, because live state alone cannot see a revert from the far
  side: a reverted attach leaves a `removed` row whose company really is gone, which the gate
  reads as a genuine departure. `mark_window_attachments` pairs the two rows so the round trip
  publishes nothing in either direction.
- **One pass, one card, per (film, event type)** (D-7). A film gaining its studio, its
  financier and its production arm in one TMDB edit is one beat and one body naming all three.
  Both types group the same way, unlike the credit half — where detachments keep a
  per-observation grain because they never pass through a quarantine release that would
  collapse them.
- **A removal card supersedes the attach card it corrects** (D-2), per company, exactly as
  `cast_removed` / `crew_removed` do per person.
- **Confidence is `rumored`** for the reason a credit attachment is (ADR-0002 makes TMDB the
  record for its own *scalar* fields, and a company row is not one), published only after the
  quarantine window — surviving which is a catalog attach card's confirmation (EF-8).

**A company swap is one card, or none** (NEU-3076, CONTEXT.md **Company swap**). One observation
in which a film both gains and loses companies cards as one `company_replaced` event, "B replaces
A as a production company", not as an attach card beside a removal card. Before anything else,
changes between companies of one **company group** cancel out within their observation
(`catalog.company_group`): TMDB relabelling Columbia Pictures as Sony Pictures is not news. What
is left decides the card: both directions make one swap, one direction a plain card as before.
Only changes of the same observation pair up; two changes a day apart are two cards.

A swap card is a removal as far as supersession goes, for the companies that left, and is never
superseded itself: it is also the only record that the old studio left. For the suppression
check it reads as an attachment for the companies that arrived and a removal for those that left.

**A departure undone inside the hold publishes nothing**, in both orders (NEU-3076 D-8). An
attachment that is reverted leaves a `removed` row that `mark_window_attachments` pairs with it;
a company that leaves and comes back leaves an `added` row that is a **return**, and a return
whose company has no card is dropped. History for both marks is read one hold further back than
the backlog, so a return that matures at the end of its hold still finds its departure.

**No prior-attach-card gate.** `cast_removed` / `crew_removed` card only for people who already have
a visible attachment card of their class (NEU-1200's gate 1, NR-10). That rule is deliberately *not*
mirrored, and the reason is the baseline rule: every film in the catalog on the day this ships has
its companies recorded as a baseline, so almost no studio on almost any film has an attach card for
years to come. Requiring one would silence essentially every detachment the phase could raise, which
is half of what EF-3 promises a studio follower. A detachment with no attachment card is a
complete beat on its own — "Legendary is no longer listed as a production company" needs no
prior card to be news — where a person's is not, because the credit half's cards are the only
reason a reader knew they were attached.

**Sanity hold: a company attached to too many films in one observation day** (D-8's shape, its
own threshold). Stateless — no `ingest.credit_hold` row, and that is a decision rather than an
omission. Two of D-8's three checks have no company analogue at all (a studio has no birthday
and does not die), and the third, the burst, is the one whose *release* condition the credit
half has to keep a row for only because it detects on the append-only `recorded` count and so
could never release on it. Detecting on the live count instead makes release automatic and the
row unnecessary: a burst TMDB has reverted below the threshold cards its survivors on the next
pass by itself. What is lost with the row is the admin-facing escape hatch
(`ingest.credit_holds`), which is why the threshold is set well above what a real studio does
in a day — see `SWEEP_COMPANY_SANITY_MAX_FILMS_PER_DAY`.

Contract with the pipeline conventions, matching the other phases: one session per item so a
failure never rolls back the others, `record_progress` against the run id, abort after N
consecutive failures, and **no `finalize_run`** — all phases share one `ingest_run` row.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.company_group import cancel_same_group
from upmovies.catalog.models import FilmCompanyChange, FilmProductionCompany, ProductionCompany
from upmovies.ingest.runs import record_progress
from upmovies.ingest.sweep.phase import AbortGuard, Heartbeat, owned_session
from upmovies.ingest.sweep.seeds import SessionFactory
from upmovies.ingest.tmdb.company_history import COMPANY_ADDED, COMPANY_REMOVED
from upmovies.news.attachment_confirm import stamp_prior_story_cards
from upmovies.news.catalog_events import (
    COMPANY_ATTACHED_EVENT_TYPE,
    COMPANY_EVENT_TYPES,
    COMPANY_REMOVED_EVENT_TYPE,
    COMPANY_REPLACED_EVENT_TYPE,
)
from upmovies.news.models import Event
from upmovies.news.subject_key import (
    company_ids_in,
    company_left_subject_token,
    company_subject_token,
    swap_sides,
)
from upmovies.news.supersede import supersede_prior_entity_cards
from upmovies.synthesize.deterministic import (
    CompaniesAttached,
    CompaniesDetached,
    CompaniesReplaced,
    CompanyAttached,
    CompanyDetached,
    write_deterministic_summary,
)

log = logging.getLogger(__name__)

# Which event type each `film_company_change.change` cards as. The dict is the registration:
# a third `change` value would fail to subscript it rather than card as something arbitrary.
COMPANY_CHANGE_EVENT_TYPES: dict[str, str] = {
    COMPANY_ADDED: COMPANY_ATTACHED_EVENT_TYPE,
    COMPANY_REMOVED: COMPANY_REMOVED_EVENT_TYPE,
}


@dataclass(frozen=True)
class CompanyChangeRow:
    """One row of `catalog.film_company_change`, with its company named."""

    film_id: UUID
    company_id: int
    name: str
    change: str
    changed_at: datetime
    attached_in_window: bool = False
    """Whether this film's history holds an earlier `added` row for this company in the rows
    read (the window plus one hold, NEU-3076) — set by `mark_window_attachments`, meaningful only
    on a `removed` row.

    It is what tells a *round trip* from a *departure*. A company on a film since its baseline
    has no `added` row at all, so its departure is a complete beat on its own; a company that
    attached inside the window and left again has one, and if that attachment never published
    the departure is a card about something no reader was ever told."""
    returned_in_window: bool = False
    """Whether this `added` row is a **return**: the first row read for this film and company
    is a `removed` (NEU-3076 D-8). Set by `mark_returns`, meaningful only on an `added` row.

    `attached_in_window`'s mirror. A company that left and came back inside the hold leaves a
    `removed` row the quarantine withholds, because the company is back, and an `added` row it
    lets through for the same reason. Without the mark that `added` row would card "now listed"
    about a company no reader was told had left."""
    stamped: bool = False
    """Whether a story card already published this change (`carded_by_event_id`). Stamped rows
    are read only so they can cancel a same-group change in their observation, then dropped."""

    @property
    def event_type(self) -> str:
        return COMPANY_CHANGE_EVENT_TYPES[self.change]


@dataclass(frozen=True)
class CompanyGroup:
    """The company changes one sweep pass collapsed for one film and one event type, and the
    single event they card as. A `company_replaced` group holds both directions of one
    observation; the others hold one direction, across observations."""

    film_id: UUID
    event_type: str
    changes: tuple[CompanyChangeRow, ...]
    """Ordered by company name, then id.

    TMDB's payload order — which does carry meaning, the lead studio first — is not recorded:
    `film_production_company` is a two-column join with no ordinal, and adding one to carry it
    through the rebuild is a schema change EF-5 did not ask for. Name order is the honest
    alternative: it is stable across passes, which is what keeps a regrouped card rendering
    identically, and it is not a ranking the data cannot support.
    """

    @property
    def changed_at(self) -> datetime:
        """The *latest* `changed_at` in the group, which the event stores as `occurred_at`
        (D-7) — the credit half's rule and its reasoning in full: a burst is news when its last
        member landed, and a pass collapsing a strictly larger burst lands on a strictly later
        timestamp, so it never collides with the card the smaller burst already wrote under
        `uq_event_catalog_change`."""
        return max(c.changed_at for c in self.changes)

    @property
    def arrived(self) -> tuple[CompanyChangeRow, ...]:
        return tuple(c for c in self.changes if c.change == COMPANY_ADDED)

    @property
    def left(self) -> tuple[CompanyChangeRow, ...]:
        return tuple(c for c in self.changes if c.change == COMPANY_REMOVED)


@dataclass
class CompanyEventResult:
    """What one company-events pass read and wrote."""

    changes_read: int = 0
    events_created: int = 0
    skipped: int = 0
    """Groups that were already carded by an earlier pass over the same rolling window, and films
    whose every change was already carded. The steady state, not a problem."""
    same_group: int = 0
    """Change rows inside the window dropped because a change to the same **company group**
    cancelled them in their observation (NEU-3076 D-2). Stamped rows take part in the
    cancellation but are not counted, as `changes_read` does not count them.

    The one place a wrong entry in `catalog.company_group.KNOWN_GROUPS` would show: a real
    change it hides cards nothing and leaves no other trace."""
    held: int = 0
    """Change rows the quarantine gate withheld this pass (D-3): still inside the window, or
    already reverted and so never true. Read against `changes_read` and **not** as a health
    signal, for the reason `CreditEventResult.held` documents — in steady state the reverted
    rows dominate it, which is the gate working."""
    bursts_held: int = 0
    """Change rows the sanity check withheld this pass: one company reaching too many films in
    one observation day. Apart from `held`, because unlike quarantine's number every row
    counted here is a specific claim about a named company that somebody can go and look at."""
    story_published: int = 0
    """Change rows the backward stamp found a story card had already published (D-5, EF-13).
    `CreditEventResult.story_published` for studios, and counted apart from `skipped` for the
    same reason: these rows never enter this phase's backlog at all."""
    failures: int = 0
    aborted: bool = False
    abort_error: str | None = None


def observation_day(changed_at: datetime) -> date:
    """The UTC day a change was observed on — the burst check's bucket, on
    `credit_events.observation_day`'s reasoning: `changed_at` is the time *we* recorded the
    diff at, and a local boundary would split one editor's session across two buckets."""
    return changed_at.astimezone(UTC).date()


async def load_company_backlog(session: AsyncSession, *, since: datetime) -> list[CompanyChangeRow]:
    """Every company change recorded at or after `since`, oldest first, in both directions,
    **including** the ones a story already published (`stamped`).

    A fixed rolling window rather than a watermark, for the reason every carding phase here
    uses one: a watermark would advance past changes a *failed* sweep never carded, losing them
    permanently, and the re-read is free because a carded group is skipped.

    Stamped rows (`carded_by_event_id`, EF-13) are read so they can take part in same-group
    cancellation and are dropped right after it (`drop_same_group_changes`): a story about
    Columbia joining a film must not leave a lone "Sony Pictures is no longer listed" behind.
    """
    stmt = (
        select(
            FilmCompanyChange.film_id,
            FilmCompanyChange.company_id,
            FilmCompanyChange.change,
            FilmCompanyChange.changed_at,
            FilmCompanyChange.carded_by_event_id,
            ProductionCompany.name,
        )
        .join(ProductionCompany, ProductionCompany.id == FilmCompanyChange.company_id)
        .where(FilmCompanyChange.changed_at >= since)
        .order_by(FilmCompanyChange.changed_at, FilmCompanyChange.id)
    )
    return [
        CompanyChangeRow(
            film_id=row.film_id,
            company_id=row.company_id,
            name=row.name,
            change=row.change,
            changed_at=row.changed_at,
            stamped=row.carded_by_event_id is not None,
        )
        for row in await session.execute(stmt)
    ]


def drop_same_group_changes(
    changes: list[CompanyChangeRow],
) -> tuple[list[CompanyChangeRow], list[CompanyChangeRow]]:
    """Cancel out same-group changes within each observation (NEU-3076 D-2). Pure. Returns
    `(kept, dropped)`, each in the given order.

    An observation is one `(film, changed_at)`: every row one ingest wrote shares its
    timestamp, because they are written in one transaction. Changes from different
    observations never cancel, however close (D-6). The rule itself, which is not one for one,
    is `catalog.company_group.cancel_same_group`'s.

    Stamped rows take part and are kept for the caller to drop, so a cancellation never depends
    on whether a story happened to publish one side first.
    """
    observations: dict[tuple[UUID, datetime], list[int]] = {}
    for index, change in enumerate(changes):
        observations.setdefault((change.film_id, change.changed_at), []).append(index)
    cancelled: set[int] = set()
    for indices in observations.values():
        rows = [changes[i] for i in indices]
        arrived = [(c.company_id, c.name) for c in rows if c.change == COMPANY_ADDED]
        left = [(c.company_id, c.name) for c in rows if c.change == COMPANY_REMOVED]
        if not arrived or not left:
            continue
        kept_arrived, kept_left = cancel_same_group(arrived, left)
        keep = {(COMPANY_ADDED, company_id) for company_id, _ in kept_arrived} | {
            (COMPANY_REMOVED, company_id) for company_id, _ in kept_left
        }
        cancelled.update(
            i for i in indices if (changes[i].change, changes[i].company_id) not in keep
        )
    kept = [c for i, c in enumerate(changes) if i not in cancelled]
    dropped = [c for i, c in enumerate(changes) if i in cancelled]
    return kept, dropped


def mark_window_attachments(changes: list[CompanyChangeRow]) -> list[CompanyChangeRow]:
    """Stamp every `removed` row that has an earlier `added` row for the same (film, company)
    in the rows given. Pure; order preserved.

    Computed over the **whole history read** (the window plus one hold, NEU-3076), before
    either gate runs, because the attachment this
    asks about is usually one quarantine is *holding* — that is the entire case it exists for.
    A revert writes two rows, an `added` and a `removed`, and the gate judges each on live
    state alone: the `added` is withheld because the company is gone, and the `removed` sails
    through for the very same reason. Live state cannot tell those two rows apart, so the
    pairing has to be read off the history.
    """
    attached: set[tuple[UUID, int]] = set()
    marked: list[CompanyChangeRow] = []
    for change in sorted(changes, key=lambda c: c.changed_at):
        key = (change.film_id, change.company_id)
        if change.change == COMPANY_ADDED:
            attached.add(key)
            marked.append(change)
        else:
            marked.append(replace(change, attached_in_window=key in attached))
    return marked


def mark_returns(changes: list[CompanyChangeRow]) -> list[CompanyChangeRow]:
    """Stamp every `added` row whose film and company's first row read is a `removed` (NEU-3076
    D-8): a company coming back after leaving. Pure; order preserved.

    `mark_window_attachments`' mirror, over the same history and for the same reason: the
    departure this pairs with is usually one quarantine is holding, because the company is back
    on the film, so only the history can say the arrival is the far side of it. Whether the
    return cards is `_uncarded_changes`' question: it does only when the departure did.
    """
    first: dict[tuple[UUID, int], str] = {}
    for change in sorted(changes, key=lambda c: c.changed_at):
        first.setdefault((change.film_id, change.company_id), change.change)
    return [
        replace(
            change, returned_in_window=first[(change.film_id, change.company_id)] == COMPANY_REMOVED
        )
        if change.change == COMPANY_ADDED
        else change
        for change in changes
    ]


async def _present_attachments(
    session: AsyncSession, *, film_ids: set[UUID]
) -> set[tuple[UUID, int]]:
    """The `(film_id, company_id)` pairs `catalog.film_production_company` holds right now, for
    the films asked about. One query for the whole backlog."""
    if not film_ids:
        return set()
    stmt = select(FilmProductionCompany.film_id, FilmProductionCompany.company_id).where(
        FilmProductionCompany.film_id.in_(film_ids)
    )
    return {(film_id, company_id) for film_id, company_id in await session.execute(stmt)}


async def quarantine_company_changes(
    session: AsyncSession,
    *,
    changes: list[CompanyChangeRow],
    now: datetime,
    quarantine_hours: int,
) -> tuple[list[CompanyChangeRow], list[CompanyChangeRow]]:
    """Split the backlog into the changes eligible to card and the ones still held (D-3).
    Returns `(eligible, held)`.

    Two conditions, both required. The window must be fully observed —
    `changed_at + quarantine_hours <= now` — **and** live state must still agree with the
    change: an `added` row's company still on the film, a `removed` row's company still off it.
    The second is what makes this a quarantine rather than a delay, and it is the whole flap
    gate for the removal half: an attach reverted inside the window, or a detach reverted
    inside it, is not a beat that happened late but one that never happened, and it must
    publish nothing at all.

    Both conditions are re-evaluated from scratch on every pass, because both are properties of
    *now* rather than of the row. No `pending` state is written anywhere: the rolling window is
    the queue, which is why the hold has to fit inside it with room for the pass that observes
    it (`validate_sweep_configuration`, NEU-1401).

    `0` disables both conditions together, reverting to immediate carding — the setting is one
    switch, and holding a change for no time while still requiring live state to agree with it
    would be a third behaviour nobody asked for.
    """
    if quarantine_hours <= 0 or not changes:
        return changes, []
    hold = timedelta(hours=quarantine_hours)
    aged: list[CompanyChangeRow] = []
    held: list[CompanyChangeRow] = []
    for change in changes:
        # `<=`, so a change lands the pass it turns eligible rather than the one after.
        (aged if change.changed_at + hold <= now else held).append(change)
    if not aged:
        return [], held
    present = await _present_attachments(session, film_ids={c.film_id for c in aged})
    eligible: list[CompanyChangeRow] = []
    for change in aged:
        attached = (change.film_id, change.company_id) in present
        if attached == (change.change == COMPANY_ADDED):
            eligible.append(change)
        else:
            held.append(change)
    return eligible, held


async def _burst_days(
    session: AsyncSession,
    *,
    company_days: set[tuple[int, date]],
    max_films_per_day: int,
) -> set[tuple[int, date]]:
    """The `(company, UTC day)` pairs whose attachment run is large enough to withhold.

    Counted on **live** state — attachments recorded that day that
    `catalog.film_production_company` still backs — rather than on the append-only history the
    credit half detects on. That is what makes the check releasable without a hold row: a
    defacement run TMDB has reverted below the threshold stops being held by itself, on the
    next pass, where a recorded-count rule could never stop holding it.

    The cost of reading live state is the one the credit half's `BurstCount` names: a partial
    revert lets the survivors through. That is the right trade here, because the survivors of a
    reverted run are, by the same live read, exactly the attachments TMDB still asserts — and
    because nothing else can ever let them out.
    """
    if not company_days or max_films_per_day <= 0:
        return set()
    days = {day for _, day in company_days}
    lower = datetime.combine(min(days), time.min, tzinfo=UTC)
    upper = datetime.combine(max(days) + timedelta(days=1), time.min, tzinfo=UTC)
    stmt = (
        select(
            FilmCompanyChange.company_id,
            FilmCompanyChange.film_id,
            FilmCompanyChange.changed_at,
        )
        .join(
            FilmProductionCompany,
            (FilmProductionCompany.film_id == FilmCompanyChange.film_id)
            & (FilmProductionCompany.company_id == FilmCompanyChange.company_id),
        )
        .where(
            FilmCompanyChange.change == COMPANY_ADDED,
            FilmCompanyChange.company_id.in_({company_id for company_id, _ in company_days}),
            FilmCompanyChange.changed_at >= lower,
            FilmCompanyChange.changed_at < upper,
        )
    )
    films: dict[tuple[int, date], set[UUID]] = {}
    for row in await session.execute(stmt):
        key = (row.company_id, observation_day(row.changed_at))
        # The date range above is a bounding box over every day asked about, so it also returns
        # the days between them — which belong to nobody's question.
        if key not in company_days:
            continue
        films.setdefault(key, set()).add(row.film_id)
    return {key for key, film_ids in films.items() if len(film_ids) >= max_films_per_day}


async def sanity_holds(
    session: AsyncSession, *, changes: list[CompanyChangeRow], max_films_per_day: int
) -> tuple[list[CompanyChangeRow], list[CompanyChangeRow]]:
    """Split the quarantine's survivors into the ones that may card and the ones the burst
    check withholds. Returns `(eligible, held)`.

    Attachments only. A company *leaving* many films in one day is a studio's output being
    recatalogued or a duplicate company id being merged away — visible, reversible, and not the
    shape of defacement the check is for; withholding those detachments would suppress a real
    signal to guard against a hypothetical one.

    A `max_films_per_day` of 0 turns the check off. Unlike the credit half's thresholds that is
    permitted here rather than refused at boot, because nothing is being released: with no hold
    rows to strand, turning the check off just cards what it would have withheld.
    """
    if max_films_per_day <= 0 or not changes:
        return changes, []
    attachments = [c for c in changes if c.change == COMPANY_ADDED]
    burst = await _burst_days(
        session,
        company_days={(c.company_id, observation_day(c.changed_at)) for c in attachments},
        max_films_per_day=max_films_per_day,
    )
    if not burst:
        return changes, []
    eligible: list[CompanyChangeRow] = []
    held: list[CompanyChangeRow] = []
    for change in changes:
        if (
            change.change == COMPANY_ADDED
            and (
                change.company_id,
                observation_day(change.changed_at),
            )
            in burst
        ):
            held.append(change)
            log.info(
                "company burst hold: company %s on film %s (%s)",
                change.company_id,
                change.film_id,
                change.changed_at.isoformat(),
            )
        else:
            eligible.append(change)
    return eligible, held


def group_company_changes(changes: list[CompanyChangeRow]) -> list[CompanyGroup]:
    """One group — and so one event — per company swap, then per (film, event type) for the
    rest of this pass. Pure.

    **A swap first** (NEU-3076 D-3): an observation in which both directions are still present
    is one `company_replaced` group, however many companies are on each side. The caller passes
    only what survived every gate and the suppression check, so a swap with one half still held
    or already carded cards that half as a plain change, which is also what keeps the deploy
    from repeating a swap already published as two cards.

    Burst collapsing (D-7) for the rest, on `group_attachments`' terms: the caller passes exactly
    the changes this pass will card, so "the pass" needs no key of its own, and `changed_at` is
    therefore not part of the key. A film that gained two studios two days apart and released
    both from quarantine together is one beat.

    One row per `(company, observation)` survives, which matters for the same reason it does on
    the credit side: a company that attached, detached and re-attached has two `added` rows in
    one backlog, and they are two beats rather than a duplicate — so the key keeps the
    observation, and whether the re-attachment shares a body with the attachment it repeats is
    `_uncarded_changes`' question, asked later and per company.
    """
    observations: dict[tuple[UUID, datetime], list[CompanyChangeRow]] = {}
    for change in changes:
        observations.setdefault((change.film_id, change.changed_at), []).append(change)
    swaps: list[CompanyGroup] = []
    rest: list[CompanyChangeRow] = []
    for (film_id, _), rows in observations.items():
        if {c.change for c in rows} == {COMPANY_ADDED, COMPANY_REMOVED}:
            swaps.append(
                CompanyGroup(
                    film_id=film_id,
                    event_type=COMPANY_REPLACED_EVENT_TYPE,
                    changes=_one_per_company_direction_observation(
                        sorted(
                            rows, key=lambda c: (c.change != COMPANY_ADDED, c.name, c.company_id)
                        )
                    ),
                )
            )
        else:
            rest.extend(rows)
    groups: dict[tuple[UUID, str], list[CompanyChangeRow]] = {}
    for change in rest:
        groups.setdefault((change.film_id, change.event_type), []).append(change)
    return [
        CompanyGroup(
            film_id=film_id,
            event_type=event_type,
            changes=_one_per_company_direction_observation(
                sorted(grouped, key=lambda c: (c.name, c.company_id))
            ),
        )
        for (film_id, event_type), grouped in groups.items()
    ] + swaps


def _one_per_company_direction_observation(
    changes: list[CompanyChangeRow],
) -> tuple[CompanyChangeRow, ...]:
    """The first change per `(company, direction, changed_at)`, order preserved — see
    `group_company_changes`."""
    seen: set[tuple[int, str, datetime]] = set()
    kept: list[CompanyChangeRow] = []
    for change in changes:
        key = (change.company_id, change.change, change.changed_at)
        if key not in seen:
            seen.add(key)
            kept.append(change)
    return tuple(kept)


async def _already_carded(
    session: AsyncSession, *, film_id: UUID, event_type: str, changed_at: datetime
) -> bool:
    """Whether this exact observation already has its card — the fast path under
    `uq_event_catalog_change`, whose triple this is."""
    carded = exists().where(
        Event.film_id == film_id,
        Event.event_type == event_type,
        Event.provenance == "catalog",
        Event.occurred_at == changed_at,
    )
    return bool((await session.execute(select(carded))).scalar())


async def _latest_company_event_types(session: AsyncSession, *, film_id: UUID) -> dict[int, str]:
    """Per-company latest card among the company types, keyed by company id, as attached or
    removed. One query, no per-company roundtrips.

    A swap card (NEU-3076) reads as `company_attached` for the companies that arrived and as
    `company_removed` for the ones that left: that is what it told the reader about each."""
    stmt = (
        select(Event.subject_key, Event.event_type)
        .where(
            Event.film_id == film_id,
            Event.event_type.in_(COMPANY_EVENT_TYPES),
            Event.subject_key.isnot(None),
        )
        .order_by(Event.occurred_at.desc(), Event.created_at.desc())
    )
    latest: dict[int, str] = {}
    for subject_key, event_type in await session.execute(stmt):
        if event_type == COMPANY_REPLACED_EVENT_TYPE:
            arrived, left = swap_sides(subject_key)
            for company_id in arrived:
                latest.setdefault(company_id, COMPANY_ATTACHED_EVENT_TYPE)
            for company_id in left:
                latest.setdefault(company_id, COMPANY_REMOVED_EVENT_TYPE)
            continue
        for company_id in company_ids_in(subject_key):
            latest.setdefault(company_id, event_type)
    return latest


def _uncarded_changes(
    changes: list[CompanyChangeRow], *, latest: dict[int, str]
) -> list[CompanyChangeRow]:
    """The changes of one film that should still be carded, given `latest`
    (`_latest_company_event_types`). Pure.

    Asked per change and **before** grouping (NEU-3076), because what survives decides whether a
    swap forms: a swap whose one half was already carded cards the other half alone.

    State-aware, the way `_uncarded_attachments` is: for each company, the most recent card
    among the two company types says what the reader was last told, and the change is
    suppressed only when that already says what this group would say. *The latest card for a
    company reflects its current attachment state* is the invariant, and it is what makes
    attach → detach → re-attach read as three cards while a re-read of the same rolling window
    adds none.

    A company is only ever suppressed individually: three studios attaching where one was
    already carded still cards the other two.

    **A departure the reader was never told to expect is suppressed too**, and that is the one
    place the two directions are not symmetric. A company with no card on this film at all is
    either attached since the film's baseline — in which case its departure is a complete beat,
    which is why there is no prior-attach-card gate here — or it attached inside this window and
    the attachment never published, which is what a reverted edit looks like from the far side.
    `attached_in_window` separates the two, and only the second is dropped: carding it would
    announce that a studio had left a film it was never reported as joining, which is precisely
    the correction-card the quarantine window exists to avoid publishing.

    **A return the reader was never told to expect is suppressed the same way** (NEU-3076 D-8):
    a company that left and came back, whose departure never carded, is back where the reader
    last knew it to be.
    """
    kept: list[CompanyChangeRow] = []
    for change in changes:
        carded_as = latest.get(change.company_id)
        if carded_as == change.event_type:
            continue
        if carded_as is None and (change.attached_in_window or change.returned_in_window):
            continue
        kept.append(change)
    return kept


async def supersede_prior_company_cards(
    session: AsyncSession, *, removal: Event, company_ids: Sequence[int] | None = None
) -> int:
    """Mark the attach card each company named on `removal` was current on (D-2).

    The rule and its reasoning are `news.supersede.supersede_prior_entity_cards`'; this is the
    studio spelling of it — `company_attached` cards, matched on `company:<id>` tokens.

    `company_ids` overrides where the ids come from (D-1446.5). The carding path here leaves it
    unset and the ids are read off the removal's own `subject_key`, which is what a catalog
    detach card carries. A **story**-formed `company_removed` card carries no token at all —
    resolution runs after clustering — so its callers name the resolved companies explicitly.

    Returns the number of cards marked. Caller owns the commit; `removal` must be flushed so
    its id exists for the FK.
    """
    ids = company_ids_in(removal.subject_key) if company_ids is None else company_ids
    return await supersede_prior_entity_cards(
        session,
        removal=removal,
        attach_type=COMPANY_ATTACHED_EVENT_TYPE,
        kind="company",
        entity_ids=list(ids),
    )


def _summary_change(
    group: CompanyGroup,
) -> CompaniesAttached | CompaniesDetached | CompaniesReplaced:
    arrived = tuple(CompanyAttached(name=c.name) for c in group.arrived)
    left = tuple(CompanyDetached(name=c.name) for c in group.left)
    if group.event_type == COMPANY_REPLACED_EVENT_TYPE:
        return CompaniesReplaced(arrived=arrived, left=left)
    if group.event_type == COMPANY_ATTACHED_EVENT_TYPE:
        return CompaniesAttached(companies=arrived)
    return CompaniesDetached(companies=left)


async def _card_group(session: AsyncSession, *, group: CompanyGroup) -> bool:
    """Create the event and its deterministic summary for one group, or report that it was
    already carded. One transaction covers both writes — and, for a removal or a swap, the
    supersession marks on the attach cards it corrects — so a card can never reach the feed
    without the summary row every read path inner-joins, nor a removal with its original still
    reading `published`. Caller owns the commit.

    The group holds only changes that survived the suppression check (`_card_film`), so it is
    dated by exactly the companies it names: under burst collapsing a date taken from changes
    the card will not name would misdate it and could collide with a card holding that time.

    A swap card's `subject_key` carries `company:<id>` for every company on both sides, so it
    reaches both studios' followers, then a `company_left:<id>` marker per company that left.
    """
    if await _already_carded(
        session, film_id=group.film_id, event_type=group.event_type, changed_at=group.changed_at
    ):
        return False
    tokens = [company_subject_token(c.company_id) for c in group.changes]
    if group.event_type == COMPANY_REPLACED_EVENT_TYPE:
        tokens += [company_left_subject_token(c.company_id) for c in group.left]
    event = Event(
        film_id=group.film_id,
        event_type=group.event_type,
        confidence="rumored",
        provenance="catalog",
        occurred_at=group.changed_at,
        region=None,
        subject_key=tokens,
    )
    session.add(event)
    await session.flush()
    await write_deterministic_summary(
        session,
        event_id=event.id,
        change=_summary_change(group),
        source_updated_at=event.updated_at,
    )
    if group.left:
        await supersede_prior_company_cards(
            session, removal=event, company_ids=[c.company_id for c in group.left]
        )
    return True


async def _card_film(
    session: AsyncSession, *, film_id: UUID, changes: list[CompanyChangeRow]
) -> tuple[int, int]:
    """Card one film's eligible changes: suppress what was already carded, group what is left
    (swaps first), and card each group. Returns `(created, skipped)`. Caller owns the commit.

    One film per transaction, where this used to be one group: whether a swap forms depends on
    which of its changes survive suppression, so suppression and grouping run together, per
    film. A film whose every change was already carded counts as one skip.
    """
    latest = await _latest_company_event_types(session, film_id=film_id)
    survivors = _uncarded_changes(changes, latest=latest)
    if not survivors:
        return 0, 1
    created = skipped = 0
    for group in group_company_changes(survivors):
        if await _card_group(session, group=group):
            created += 1
        else:
            skipped += 1
    return created, skipped


async def run_company_events(
    *,
    session_factory: SessionFactory,
    run_id: UUID,
    now: datetime,
    lookback_days: int,
    quarantine_hours: int = 0,
    max_films_per_day: int = 0,
    story_confirm_days: int = 0,
    failure_threshold: int = 10,
) -> CompanyEventResult:
    """Card every production-company attachment and detachment TMDB recorded in the window,
    less the ones quarantine and the burst check are still holding.

    Both gates default to off — `quarantine_hours` to 0 rather than the setting's 72, and the
    threshold likewise — the same way the credit phases' do: the caller that has a `Settings`
    passes the tuned values, and every other caller gets the plain behaviour it was written
    against. No TMDB client, unlike the credit attachment phase: the two checks that need one
    are the person-date checks, which have no company analogue.

    `story_confirm_days` is `SWEEP_STORY_CONFIRM_DAYS`, the same window the credit phase passes
    to the same function, and defaults to off on the same reasoning.
    """
    result = CompanyEventResult()
    guard = AbortGuard(session_factory, run_id, failure_threshold)
    heartbeat = Heartbeat(session_factory, run_id)
    since = now - timedelta(days=lookback_days)
    # The round-trip marks read one hold further back than the backlog (NEU-3076): a return
    # that matures at the end of its hold must still find a departure that has left the window.
    history_since = since - timedelta(hours=max(quarantine_hours, 0))

    async with owned_session(session_factory) as s:
        # Before the backlog is read, because stamping is what takes a row *out* of it
        # (NEU-1371, D-5, and EF-13's organisation half). A trade breaking a studio's
        # attachment days before TMDB records it is the ordinary case, and by the time the
        # change lands the cluster stage has long finished with that story — so this backward
        # direction is the only one the organisation kinds have (D-1446.6).
        result.story_published = await stamp_prior_story_cards(
            s, since=since, within_days=story_confirm_days, kinds=("company",)
        )
        await s.commit()
    async with owned_session(session_factory) as s:
        # In this order (NEU-3076): same-group changes cancel before anything reads the history,
        # so a silent swap never marks a later real departure as a round trip; stamped rows go
        # only after they have cancelled; and only rows inside the window may card.
        loaded, cancelled = drop_same_group_changes(
            await load_company_backlog(s, since=history_since)
        )
        history = mark_returns(mark_window_attachments([c for c in loaded if not c.stamped]))
        backlog = [c for c in history if c.changed_at >= since]
        # Same session as the load: both gates read live `film_production_company` state
        # against the backlog just read, and a second session could straddle a refresh that
        # rebuilt those rows mid-check.
        eligible, held = await quarantine_company_changes(
            s, changes=backlog, now=now, quarantine_hours=quarantine_hours
        )
        eligible, burst_held = await sanity_holds(
            s, changes=eligible, max_films_per_day=max_films_per_day
        )
    # The whole unstamped window, not what survived the gates: "read 40, carded 2, held 37" is
    # the shape that says the phase is working, and netting those rows out of the read count
    # would make a quarantine that holds everything look like an empty window.
    window_cancelled = [c for c in cancelled if c.changed_at >= since and not c.stamped]
    result.same_group = len(window_cancelled)
    result.changes_read = len(backlog) + result.same_group
    result.held = len(held)
    result.bursts_held = len(burst_held)
    by_film: dict[UUID, list[CompanyChangeRow]] = {}
    for change in eligible:
        by_film.setdefault(change.film_id, []).append(change)
    log.info(
        "company events: %d changes on %d films since %s "
        "(%d same group, %d held, quarantine %dh; %d burst)",
        result.changes_read,
        len(by_film),
        since.isoformat(),
        result.same_group,
        result.held,
        quarantine_hours,
        result.bursts_held,
    )

    for film_id, changes in by_film.items():
        await heartbeat.tick()
        try:
            async with owned_session(session_factory) as s:
                created, skipped = await _card_film(s, film_id=film_id, changes=changes)
                if created:
                    await record_progress(s, run_id, processed_delta=created)
                await s.commit()
        except IntegrityError:
            # `uq_event_catalog_change` is the structural backstop under the skip check, so
            # reaching it means a concurrent writer got there first — the film *is* carded.
            log.info("company changes on film %s were carded concurrently", film_id)
            result.skipped += 1
            guard.succeeded()
            continue
        except Exception:
            # One unwritable event must not cost the rest of the backlog.
            log.exception("carding companies for film %s failed", film_id)
            result.failures += 1
            if await guard.failed():
                result.aborted = True
                result.abort_error = f"aborted after {guard.consecutive} consecutive failures"
                log.error("company events: %s", result.abort_error)
                return result
            continue
        guard.succeeded()
        result.events_created += created
        result.skipped += skipped

    log.info(
        "company events: %d created, %d already carded, %d same group, %d held, "
        "%d burst held, %d failed",
        result.events_created,
        result.skipped,
        result.same_group,
        result.held,
        result.bursts_held,
        result.failures,
    )
    return result
