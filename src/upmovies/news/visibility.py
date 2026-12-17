"""Which events reach users — by type, by the market a release date belongs to, and by who is
asking.

This lives in `news/` rather than `public/` because it is a fact about events, not about the
read API: the public read path, the synthesize *write* path (NEU-969) and the M7 notify pass
(NEU-1379) all depend on it. Keeping it here stops "which events are hidden" from becoming an
implicit contract between them — add a type to `HIDDEN_EVENT_TYPES`, or change what counts as a
visible market, and every side follows.

That last point is why `region_visible` moved here from `public.service` rather than being
re-derived: a decision pass that queued a digest line about a release date no surface will show
it on would be mailing news the product denies (NEU-1379).

**Who a card is for** (NEU-3066, ADR-0019's amendment). `visible_events()`, `region_visible()`
and `feed_visible()` say whether a card exists for users at all; `for_everyone()` says whether
it is for *every* user, or only for the followers of the studio or franchise it is about. A
**follower-only** card — a company or collection joining or leaving a film, with no story
behind it — reaches that entity's followers and its page and nobody else. The surfaces that
list a film's beats to everyone (the feed, the film page, the sitemap) and the title half of a
follow add `for_everyone()`; the entity pages and the entity half of a follow do not. That is
why it is its own predicate rather than a term of `feed_visible()`, which the entity pages read.
"""

from sqlalchemy import ColumnElement, any_, exists, or_, select
from sqlalchemy.orm.util import AliasedClass

from upmovies.catalog.models import Film
from upmovies.catalog.release_grade import PRIMARY_REGION
from upmovies.news.catalog_events import COLLECTION_EVENT_TYPES, COMPANY_EVENT_TYPES
from upmovies.news.models import Event, EventStory

# `other` is the uncategorized catch-all where residual hype lands (NEU-367). Hidden from
# users but kept in the table, so hiding stays reversible — note that events hidden at
# creation are never summarized, so un-hiding a type needs a synthesis backfill.
#
# The studio types (`COMPANY_EVENT_TYPES`) are deliberately *not* here (EF-5, NEU-1433), nor
# are `collection_attached` and `collection_removed` (NEU-1434). A studio or a franchise
# joining or leaving a film is the whole of what that follow delivers (EF-3), so hiding it
# would leave the follow with nothing to show. They are `FOLLOWER_ONLY_EVENT_TYPES` instead
# (NEU-3066): shown to that entity's followers, and to everyone once a trade reports them.
#
# `canceled` is not here either (EF-6, NEU-1435), and least of all: it is the one beat every
# follow type carries — the film's own followers and every follower of an entity attached to
# it — so hiding it would hide the thing the project exists to deliver.
HIDDEN_EVENT_TYPES = ("other",)

# The types a card is **follower-only** as, while no story has joined it (NEU-3066, D-1):
# a studio or a franchise joining or leaving a film, or one studio replacing another (NEU-3076).
# A later type of this kind must join this tuple, or it shows to everyone. `canceled` and the
# credit types are never follower-only.
FOLLOWER_ONLY_EVENT_TYPES: tuple[str, ...] = COMPANY_EVENT_TYPES + COLLECTION_EVENT_TYPES


def has_story(event: type[Event] | AliasedClass[Event] = Event) -> ColumnElement[bool]:
    """SQL predicate: this event has picked up at least one story. The news-backed classifier
    (NEU-1137) — deliberately not `Event.provenance == "story"`, which records where the event
    was *born* and is never mutated when a story attaches to it later.

    A correlated EXISTS rather than a join to `event_story`, because the grouped feed already
    aggregates per (film, day): joining would multiply a multi-source event's row and inflate
    `event_count`.

    `correlate(event)` is explicit rather than left to SQLAlchemy's auto-correlation: embedded
    somewhere `event` is not already in the enclosing FROM, this would silently widen into
    "does *any* event anywhere have a story" — true for every row, and a wrong answer rather
    than an error.

    `event` is an argument so a caller can ask it of an aliased event — the retraction link
    asks it of the correcting card (NEU-3066, D-5).
    """
    return exists(select(1).where(EventStory.event_id == event.id).correlate(event))


def for_everyone(event: type[Event] | AliasedClass[Event] = Event) -> ColumnElement[bool]:
    """SQL predicate: this card is for every reader, not only for the followers of the studio or
    franchise it is about (NEU-3066, D-1). False exactly for a **follower-only** card: one of
    `FOLLOWER_ONLY_EVENT_TYPES` with no story. Decided from `event_story`, never from
    `provenance`, so a card stops being follower-only the moment a trade reports it.

    Added by every surface that shows a film's beats to everyone, and by the title half of a
    follow; never by an entity page or an entity follow, which exist to show these cards."""
    return or_(event.event_type.notin_(FOLLOWER_ONLY_EVENT_TYPES), has_story(event))


def visible_events() -> ColumnElement[bool]:
    """SQL predicate: an event is user-facing unless its type is hidden."""
    return Event.event_type.notin_(HIDDEN_EVENT_TYPES)


def region_visible() -> ColumnElement[bool]:
    """SQL predicate: a release_date event reaches a user only when its region is global (NULL)
    or in the film's primary set — US plus the film's origin countries. Other event types are
    never region-filtered. Requires Film to be present in the query (NEU-446)."""
    return or_(
        Event.event_type != "release_date",
        Event.region.is_(None),
        Event.region == PRIMARY_REGION,
        Event.region == any_(Film.origin_country),
    )


def feed_visible() -> tuple[ColumnElement[bool], ...]:
    """The three terms every surface that *lists cards* applies: a film with a URL, a type that
    is not hidden, and a release-date region this film's readers are in.

    One tuple rather than three terms restated per surface. The flat feed, the follows page's
    `last_activity_at` and the entity pages' `/events` lists (EF-15, EF-18) all have to agree on
    what "a card a user can see" means — a page that counted a card the feed hides would date a
    follow's last activity to something the user could never find.

    The caller joins `catalog.film` and `news.event_summary` itself: the slug term and
    `region_visible` need `Film` in the query (NEU-446), and the summary join is what makes
    `EventOut.summary` non-null. Spelling the joins here would mean owning the caller's FROM.
    """
    return (Film.slug.is_not(None), visible_events(), region_visible())
