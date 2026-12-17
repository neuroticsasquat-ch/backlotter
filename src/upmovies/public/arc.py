from collections.abc import Iterable
from datetime import date

ARC_STAGES: tuple[str, ...] = (
    # A film's stage before it shoots, whether TMDB calls it rumored or planned, or gives no
    # status this map knows (NEU-3083). No event type maps here, so no update group reads as it.
    "in_development",
    # Every value from here on is an event rank: it orders a day's beats along the arc
    # (`event_stage_rank`). Only `in_development`, `shooting`, `wrapped`, `released` and
    # `canceled` are also film stages. `announced`, `cast`, `dated` and `trailer` are ranks
    # only: `announced` is the "this is real now" beat, an update a reader sees as Announced,
    # and never a film's stage (NEU-3083).
    "announced",
    "cast",
    "shooting",
    "wrapped",
    "dated",
    "trailer",
    "released",
    # Terminal, and above `released` deliberately (EF-6, NEU-1435). Nothing a film does after
    # being called off outranks having been called off, so a day that carries the cancellation
    # and anything else reads as the cancellation. A film TMDB marks `Canceled` is in this
    # stage (UX-8, NEU-3063). Every reader in this repo knows the value; a frontend built
    # before it reads the value as its first step (UX-6).
    "canceled",
)

_RANK: dict[str, int] = {stage: index for index, stage in enumerate(ARC_STAGES)}

_STATUS_BASELINE: dict[str, str] = {
    "Rumored": "in_development",
    "Planned": "in_development",
    "In Production": "shooting",
    "Post Production": "wrapped",
    "Released": "released",
    "Canceled": "canceled",
}

_EVENT_STAGE: dict[str, str] = {
    "announced": "announced",
    "casting": "cast",
    # A director or writer attaching is the "this is real now" beat, which is what `announced`
    # means here. Unmapped it would fall to `most_significant_event_type`'s -1 and rank beneath
    # every other type — a director attachment would lose to anything it shared a day with.
    "crew_attached": "announced",
    # A studio attaching is the same "this is real now" beat a director attaching is (EF-5):
    # a film with a distributor behind it has moved, and on a day that carries nothing else
    # that is what the group should read as. `company_removed` is deliberately absent, like
    # `cast_removed` and `crew_removed` (NR-9) — a detachment is a correction to an arc, not a
    # stage of one, and at -1 it yields to any real beat it shares a day with.
    "company_attached": "announced",
    # A company swap (NEU-3076) ranks as an attachment: a studio joined the film, and the one it
    # replaced is the correction half of the same beat.
    "company_replaced": "announced",
    # A film filed under a franchise is the same "this is real now" beat (EF-5, NEU-1434):
    # TMDB files a title under a collection once the sequel it belongs to is a real thing, so
    # on a day that carries nothing else that is what the group should read as.
    # `collection_removed` is absent on `company_removed`'s reasoning.
    "collection_attached": "announced",
    # A film being called off is terminal and outranks every other beat it shares a day with
    # (EF-6, NEU-1435) — if TMDB cancels a film on the day its trailer card landed, the group
    # is about the cancellation.
    "canceled": "canceled",
    "production_start": "shooting",
    "production_wrap": "wrapped",
    "release_date": "dated",
    "trailer": "trailer",
    # The film is watchable at home (D-28) — the last beat its arc has, and above the
    # `release_date` card that announced the date. On a day that carries both, availability is
    # the thing a reader can act on, so it leads.
    "now_available": "released",
}


def derive_arc_stage(status: str | None, *, opening: date | None, today: date) -> str:
    """Return a film's current arc stage, derived from TMDB data: its status and its
    **opening** (`catalog.opening`), first match wins (NEU-3064):

    1. status `Canceled` → `canceled`;
    2. an opening on or before `today` → `released`, whatever the status says, because we
       stop refreshing a film once it opens and a status that had not turned by then is frozen;
    3. an opening ahead and status `Released` → `wrapped`, because TMDB marks a film Released
       after a premiere or an opening abroad;
    4. anything else, a film with no opening included, → the status mapping, where `Rumored`,
       `Planned` and a missing or unknown status all give `in_development` (NEU-3083): the
       weakest stage claims the least.

    `today` is `catalog.opening.opening_today()`, the US Eastern day. Both keyword arguments
    are required so a call site that forgets the opening fails the typecheck.

    News events never influence the stage (NEU-452): a low-trust or fabricated beat must not
    shift a film's stage. Only TMDB's status and release dates do.
    """
    if status == "Canceled":
        return "canceled"
    if opening is not None:
        if opening <= today:
            return "released"
        if status == "Released":
            return "wrapped"
    return ARC_STAGES[_RANK[_STATUS_BASELINE.get(status or "", "in_development")]]


def event_stage_rank(event_type: str) -> int:
    """Where one event type sits on the arc — the ranking `most_significant_event_type` and
    `ordered_event_types` both sort by, exposed so a caller can order *rows* by the same
    scale rather than reimplementing it.

    A type with no arc stage (`other`, `first_look`) ranks below every stage at -1, which is
    what keeps an other-only group from outranking a real beat.
    """
    return _RANK[_EVENT_STAGE[event_type]] if event_type in _EVENT_STAGE else -1


def most_significant_event_type(event_types: Iterable[str]) -> str:
    """Return the most-significant event_type from a non-empty group, using the same
    ordering as the film arc. event_types with no arc stage (i.e. "other") rank below
    "announced", so an other-only group returns "other"."""
    return max(event_types, key=event_stage_rank)


def ordered_event_types(event_types: Iterable[str]) -> list[str]:
    """Return the distinct event_types of a group, most-significant first.

    Same ordering as `most_significant_event_type` — whose result is this list's head — so a
    caller can render the whole set of a day's beats without the lead one moving. Types
    sharing a rank (`first_look` and `other` both fall to -1) are ordered alphabetically:
    rank alone would leave them in whatever order `array_agg` returned, which is not stable
    between requests.
    """
    return sorted(set(event_types), key=lambda t: (-event_stage_rank(t), t))
