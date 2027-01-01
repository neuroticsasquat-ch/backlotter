"""`follow_queries.live_follows`: which of one account's follows are live, and that every reader
of one account's follows takes its rows from it (NEU-3472, FT-5, FT-6, FT-8, FT-9, ADR-0039).

**One graph for the whole file, seeded once** (`graph`, module-scoped): no test here changes
it. So no test in this file may take the `session` fixture, whose teardown empties the
database; they take `db`, a session that rolls back. The two tests that write (one changes
access, one removes `paid`'s follows) do it inside that transaction and never commit.

The graph:

- `free`, not entitled, follows films 1 to 7 by title. By `live_at DESC, created_at DESC,
  entity_type, entity_id` they run 1, 2, 3, 6, 4, 5, 7 (`ORDER`), so at the limit of 5 films 5
  and 7 are dormant. Film 1 is the oldest follow, made live last. Films 4, 5 and 6 share a
  `live_at`: 6 was followed later, so it is ahead of them although its key is the largest, and
  4 and 5 were followed at the same instant, so the key decides between them.
- `paid`, entitled, follows the same seven.
- `fan`, not entitled, first follows a studio, a person and film 7 at one instant, then another
  person, then four more studios (`FAN_ORDER`, latest first). So the three follows made first
  are dormant, one of each kind, and only the key's `entity_type` orders them.

Each film has one published card and one US date; each person has a casting card and the two
studios named here a `company_attached` card.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import delete, select, update

from tests.fixtures.db import reset_database
from tests.fixtures.public import ref
from upmovies.app.follow_queries import (
    follow_attribution_pairs,
    follow_last_activity,
    followed_companies,
    followed_film_uuids,
    followed_people,
    followed_tmdb_ids,
    live_follows,
    title_followed_by_any_user_clause,
)
from upmovies.app.models import Follow, User
from upmovies.app.services.digest_sender import load_slate
from upmovies.app.services.notify_service import digest_event_ids
from upmovies.catalog.models import Film, FilmReleaseDate, Person, ProductionCompany
from upmovies.config import get_settings
from upmovies.news.models import Event, EventSummary
from upmovies.news.subject_key import company_subject_token, normalize_name
from upmovies.public.service import get_my_films_calendar, get_timeline

LIMIT = 5
"""`FREE_FOLLOW_LIMIT`'s default, given to every reader here so that no test depends on the
environment's value."""

T0 = datetime(2026, 11, 1, 12, tzinfo=UTC)
SINCE = T0 - timedelta(days=1)
"""The decision pass's watermark: before every card in the graph."""
GRANTED = datetime(2099, 1, 1, tzinfo=UTC)
LAPSED = datetime(2020, 1, 1, tzinfo=UTC)

PERSON_DORMANT = 7001
PERSON_LIVE = 7002
STUDIO_DORMANT = 9000
STUDIO_LIVE = 9001
OTHER_STUDIOS = (9002, 9003, 9004)
"""Followed by `fan` and carded by nothing: they only take up the limit."""

FOLLOWED_AT: dict[int, tuple[int, int]] = {
    1: (0, 9),
    2: (6, 6),
    3: (5, 5),
    4: (1, 4),
    5: (1, 4),
    6: (2, 4),
    7: (0, 0),
}
"""Film number → the hours after `T0` of its follow's `(created_at, live_at)`, for `free` and
`paid`."""

ORDER = (1, 2, 3, 6, 4, 5, 7)
"""Those seven follows as the rule orders them."""
LIVE = ORDER[:LIMIT]
DORMANT = ORDER[LIMIT:]
ALL = tuple(FOLLOWED_AT)

FAN_FOLLOWS: tuple[tuple[int, str, int], ...] = (
    (0, "company", STUDIO_DORMANT),
    (0, "person", PERSON_DORMANT),
    (0, "title", 7),
    (1, "person", PERSON_LIVE),
    (2, "company", STUDIO_LIVE),
    (3, "company", OTHER_STUDIOS[0]),
    (4, "company", OTHER_STUDIOS[1]),
    (5, "company", OTHER_STUDIOS[2]),
)
"""`fan`'s follows, oldest first: the hours after `T0` each was made, its kind, and its entity
(a film by its number). The first three share an instant."""


def _at(hours: int) -> datetime:
    return T0 + timedelta(hours=hours)


def _film_id(n: int) -> UUID:
    """A fixed id per film, differing in the first character, so the key's order is the films'
    order under any collation."""
    return UUID(f"{n}0000000-0000-4000-8000-000000000000")


class Graph:
    """What the tests need to name in the seeded rows."""

    def __init__(self) -> None:
        self.free: UUID
        self.paid: UUID
        self.fan: UUID
        self.films: dict[int, Film] = {}
        self.film_cards: dict[int, UUID] = {}
        self.entity_cards: dict[tuple[str, int], UUID] = {}
        """The card each carded person or studio has, by `(entity_type, id)`."""

    def film_ids(self, *numbers: int) -> set[UUID]:
        return {self.films[n].id for n in numbers}

    def refs(self, *numbers: int) -> set[str]:
        return {ref(self.films[n]) for n in numbers}

    def title_keys(self, *numbers: int) -> set[tuple[str, str]]:
        return {("title", str(self.films[n].id)) for n in numbers}

    def fan_key(self, entity_type: str, entity: int) -> tuple[str, str]:
        """One of `FAN_FOLLOWS` as the follow graph keys it."""
        return (entity_type, str(self.films[entity].id if entity_type == "title" else entity))

    @property
    def fan_order(self) -> list[tuple[str, str]]:
        """`fan`'s follows as the rule orders them: latest first, and the three made at one
        instant by `entity_type` (company, person, title)."""
        return [self.fan_key(kind, entity) for _, kind, entity in reversed(FAN_FOLLOWS[3:])] + [
            self.fan_key(kind, entity) for _, kind, entity in FAN_FOLLOWS[:3]
        ]


def _user(email: str, *, entitled_until: datetime | None) -> User:
    return User(
        email=email,
        password_hash="not-a-hash",
        display_name=email,
        comp_until=entitled_until,
        entitled_until=entitled_until,
        email_verified_at=T0,
    )


def _card(
    film: Film, *, event_type: str, hours: int, subject_key: list[str] | None = None
) -> Event:
    at = _at(hours)
    return Event(
        film_id=film.id,
        event_type=event_type,
        confidence="confirmed",
        occurred_at=at,
        created_at=at,
        updated_at=at,
        provenance="story",
        status="published",
        subject_key=subject_key,
    )


@pytest.fixture(scope="module")
async def graph(test_engine, session_factory, db_inventory):
    seeded = Graph()
    release_day = datetime.now(tz=UTC) + timedelta(days=2)
    async with session_factory() as s:
        free = _user("free@example.com", entitled_until=None)
        paid = _user("paid@example.com", entitled_until=GRANTED)
        fan = _user("fan@example.com", entitled_until=None)
        s.add_all([free, paid, fan])
        for n in ALL:
            seeded.films[n] = Film(
                id=_film_id(n), tmdb_id=1000 + n, slug=f"film-{n}", title=f"Film {n}"
            )
        # The film each carded person or studio has a card on. Nobody follows these films.
        carded = {
            ("person", PERSON_DORMANT): Film(tmdb_id=2001, slug="cast-one", title="Cast One"),
            ("person", PERSON_LIVE): Film(tmdb_id=2002, slug="cast-two", title="Cast Two"),
            ("company", STUDIO_DORMANT): Film(tmdb_id=2003, slug="made-one", title="Made One"),
            ("company", STUDIO_LIVE): Film(tmdb_id=2004, slug="made-two", title="Made Two"),
        }
        names = {PERSON_DORMANT: "Bo Dormant", PERSON_LIVE: "Ada Live"}
        s.add_all([*seeded.films.values(), *carded.values()])
        s.add_all(Person(id=person_id, name=name) for person_id, name in names.items())
        s.add_all(
            ProductionCompany(id=studio, name=f"Studio {studio}")
            for studio in (STUDIO_DORMANT, STUDIO_LIVE)
        )
        await s.flush()

        for n, (created, live) in FOLLOWED_AT.items():
            for user in (free, paid):
                s.add(
                    Follow(
                        user_id=user.id,
                        entity_type="title",
                        entity_id=str(seeded.films[n].id),
                        source="manual",
                        created_at=_at(created),
                        live_at=_at(live),
                    )
                )
        for hours, entity_type, entity in FAN_FOLLOWS:
            s.add(
                Follow(
                    user_id=fan.id,
                    entity_type=entity_type,
                    entity_id=seeded.fan_key(entity_type, entity)[1],
                    source="manual",
                    created_at=_at(hours),
                    live_at=_at(hours),
                )
            )

        film_cards: dict[int, Event] = {}
        for n, film in seeded.films.items():
            card = _card(film, event_type="release_date", hours=24 + n)
            film_cards[n] = card
            s.add(card)
            s.add(
                FilmReleaseDate(
                    film_id=film.id, iso_3166_1="US", release_type=3, release_date=release_day
                )
            )
        entity_cards: dict[tuple[str, int], Event] = {}
        for (entity_type, entity_id), film in carded.items():
            card = (
                _card(
                    film,
                    event_type="casting",
                    hours=40,
                    subject_key=[normalize_name(names[entity_id])],
                )
                if entity_type == "person"
                else _card(
                    film,
                    event_type="company_attached",
                    hours=41,
                    subject_key=[company_subject_token(entity_id)],
                )
            )
            entity_cards[(entity_type, entity_id)] = card
            s.add(card)
        await s.flush()
        for card in (*film_cards.values(), *entity_cards.values()):
            s.add(
                EventSummary(
                    event_id=card.id,
                    summary="A neutral summary.",
                    model="claude-haiku-4-5",
                    prompt_version="1",
                    source_updated_at=card.occurred_at,
                )
            )
        await s.commit()

        seeded.free, seeded.paid, seeded.fan = free.id, paid.id, fan.id
        seeded.film_cards = {n: card.id for n, card in film_cards.items()}
        seeded.entity_cards = {key: card.id for key, card in entity_cards.items()}
    yield seeded
    async with test_engine.begin() as conn:
        await reset_database(conn, db_inventory)


@pytest.fixture
async def db(graph, session_factory):
    async with session_factory() as s:
        yield s
        await s.rollback()


async def _live_keys(db, user_id: UUID, *, limit: int = LIMIT) -> set[tuple[str, str]]:
    live = live_follows(user_id, free_follow_limit=limit)
    rows = await db.execute(select(live.c.entity_type, live.c.entity_id))
    return {(entity_type, entity_id) for entity_type, entity_id in rows}


# --- the rule (FT-6) ---------------------------------------------------------------------------

FAN_LIVE = {("person", str(PERSON_LIVE)), ("company", str(STUDIO_LIVE))}
"""The two of `fan`'s live follows that have a card. Its other three are studios nothing cards."""


async def test_an_entitled_accounts_follows_are_all_live(db, graph):
    assert await _live_keys(db, graph.paid) == graph.title_keys(*ALL)


async def test_a_free_accounts_live_follows_are_its_latest_by_live_at(db, graph):
    """The 5 with the latest `live_at`: film 1 is the oldest follow and was made live last, so
    it is live; film 7 was never made live again, so it is not."""
    assert await _live_keys(db, graph.free) == graph.title_keys(*LIVE)


@pytest.mark.parametrize("limit", range(1, len(ORDER) + 1))
async def test_ties_fall_to_created_at_and_then_to_the_key(db, graph, limit):
    """Read at every limit, the live follows are a prefix of `ORDER`. Films 4, 5 and 6 share a
    `live_at`: 6 was followed later, so it comes first although its key is the largest; 4 and 5
    were followed at the same instant, so the key decides."""
    assert await _live_keys(db, graph.free, limit=limit) == graph.title_keys(*ORDER[:limit])


@pytest.mark.parametrize("limit", range(LIMIT, len(FAN_FOLLOWS) + 1))
async def test_the_key_orders_by_kind_before_id(db, graph, limit):
    """`fan`'s three oldest follows were made at one instant, one of each kind, so the key's
    `entity_type` alone orders them: the studio, the person, the film."""
    assert await _live_keys(db, graph.fan, limit=limit) == set(graph.fan_order[:limit])


async def test_access_alone_decides_which_follows_are_live(db, graph):
    """Ending access and giving it back changes the answer with no write to any follow
    (ADR-0039 decision 5). Never committed: `db` rolls it back."""

    async def _set(entitled_until: datetime | None) -> None:
        await db.execute(
            update(User).where(User.id == graph.paid).values(entitled_until=entitled_until)
        )

    await _set(LAPSED)
    assert await _live_keys(db, graph.paid) == graph.title_keys(*LIVE)
    await _set(None)
    assert await _live_keys(db, graph.paid) == graph.title_keys(*LIVE)
    await _set(GRANTED)
    assert await _live_keys(db, graph.paid) == graph.title_keys(*ALL)


async def test_the_limit_counts_every_kind_of_follow_together(db, graph):
    """`fan` follows two people, five studios and one film. The limit is one number across the
    kinds, so one of each kind is dormant although no kind alone reaches the limit."""
    people = followed_tmdb_ids(graph.fan, "person", free_follow_limit=LIMIT)
    studios = followed_tmdb_ids(graph.fan, "company", free_follow_limit=LIMIT)
    films = followed_film_uuids(graph.fan, free_follow_limit=LIMIT)

    assert set((await db.execute(people)).scalars()) == {PERSON_LIVE}
    assert set((await db.execute(studios)).scalars()) == {STUDIO_LIVE, *OTHER_STUDIOS}
    assert set((await db.execute(films)).scalars()) == set()


async def test_naming_one_follow_does_not_make_a_dormant_one_live(db, graph):
    """A builder narrowed to one entity still reads the live follows: the narrowing is applied
    to what the limit left, never inside it."""

    async def _named(n: int) -> set[UUID]:
        stmt = followed_film_uuids(
            graph.free, free_follow_limit=LIMIT, entity_id=str(graph.films[n].id)
        )
        return set((await db.execute(stmt)).scalars())

    assert await _named(LIVE[-1]) == graph.film_ids(LIVE[-1])
    assert await _named(DORMANT[0]) == set()


# --- every reader agrees (FT-8) ----------------------------------------------------------------


async def _keys(db, stmt) -> set[tuple[str, str]]:
    return {(row.entity_type, row.entity_id) for row in await db.execute(stmt)}


async def test_the_timeline_shows_live_follows_cards_only(db, graph):
    of_free = await get_timeline(
        db, user_id=graph.free, free_follow_limit=LIMIT, limit=50, offset=0
    )
    of_fan = await get_timeline(db, user_id=graph.fan, free_follow_limit=LIMIT, limit=50, offset=0)

    assert {item.film_ref for item in of_free.items} == graph.refs(*LIVE)
    # One row per live follow that has a card, each through its entity: none for the dormant
    # person or studio, and no title row for film 7.
    assert [item.via is not None for item in of_fan.items] == [True, True]
    assert {(item.via.entity_type, item.via.entity_id) for item in of_fan.items if item.via} == (
        FAN_LIVE
    )


async def test_an_entitled_accounts_timeline_shows_every_follow(db, graph):
    timeline = await get_timeline(
        db, user_id=graph.paid, free_follow_limit=LIMIT, limit=50, offset=0
    )

    assert {item.film_ref for item in timeline.items} == graph.refs(*ALL)


async def test_the_my_films_calendar_shows_live_follows_dates_only(db, graph):
    of_free = await get_my_films_calendar(
        db, user_id=graph.free, free_follow_limit=LIMIT, limit=100, offset=0
    )
    of_fan = await get_my_films_calendar(
        db, user_id=graph.fan, free_follow_limit=LIMIT, limit=100, offset=0
    )

    assert {item.film_ref for item in of_free.items} == graph.refs(*LIVE)
    assert of_fan.items == []


async def test_the_decision_pass_reads_live_follows_only(db, graph):
    of_free = await digest_event_ids(db, user_id=graph.free, since=SINCE, free_follow_limit=LIMIT)
    of_fan = await digest_event_ids(db, user_id=graph.fan, since=SINCE, free_follow_limit=LIMIT)

    assert set(of_free) == {graph.film_cards[n] for n in LIVE}
    assert set(of_fan) == {
        graph.entity_cards[("person", PERSON_LIVE)],
        graph.entity_cards[("company", STUDIO_LIVE)],
    }


async def test_the_digests_reach_names_live_follows_only(db, graph):
    of_free = follow_attribution_pairs(graph.free, free_follow_limit=LIMIT)
    of_fan = follow_attribution_pairs(graph.fan, free_follow_limit=LIMIT)

    assert await _keys(db, of_free) == graph.title_keys(*LIVE)
    assert await _keys(db, of_fan) == FAN_LIVE


async def test_the_slate_lists_live_follows_dates_only(db, graph):
    today: date = datetime.now(tz=UTC).date()
    settings = get_settings().model_copy(update={"free_follow_limit": LIMIT})

    slate = await load_slate(db, user_id=graph.free, today=today, settings=settings)

    listed = {
        item.calendar.film_ref
        for kind in slate
        for day in kind.days
        for bucket in day.buckets
        for item in bucket.items
    }
    assert listed == graph.refs(*LIVE)
    assert await load_slate(db, user_id=graph.fan, today=today, settings=settings) == ()


async def test_last_activity_is_reported_for_live_follows_only(db, graph):
    of_free = follow_last_activity(graph.free, free_follow_limit=LIMIT)
    of_fan = follow_last_activity(graph.fan, free_follow_limit=LIMIT)

    assert await _keys(db, of_free) == graph.title_keys(*LIVE)
    assert await _keys(db, of_fan) == FAN_LIVE


@pytest.mark.parametrize(
    ("entity_type", "entity", "delivers"),
    [
        ("person", PERSON_LIVE, True),
        ("person", PERSON_DORMANT, False),
        ("company", STUDIO_LIVE, True),
        ("company", STUDIO_DORMANT, False),
        ("title", 7, False),
    ],
)
async def test_one_follows_last_activity_is_empty_for_a_dormant_follow(
    db, graph, entity_type, entity, delivers
):
    """The single-row form the follow routes use, of each kind: a dormant follow has no
    activity to report, whichever branch would have found its card."""
    key = graph.fan_key(entity_type, entity)

    rows = await _keys(db, follow_last_activity(graph.fan, free_follow_limit=LIMIT, only=key))

    assert rows == ({key} if delivers else set())


# --- the system-wide sets read every follow (FT-9) ---------------------------------------------


async def test_the_system_wide_sets_still_hold_a_dormant_follows_entity(db):
    assert set((await db.execute(followed_people())).scalars()) == {PERSON_DORMANT, PERSON_LIVE}
    assert STUDIO_DORMANT in set((await db.execute(followed_companies())).scalars())


async def test_a_dormant_title_follow_still_keeps_its_film_polled(db, graph):
    """With `paid`'s follows gone (inside the transaction `db` rolls back), every title follow
    left on films 5 and 7 is dormant. Somebody is still waiting on them."""
    await db.execute(delete(Follow).where(Follow.user_id == graph.paid))
    polled = select(Film.id).where(title_followed_by_any_user_clause())

    assert set((await db.execute(polled)).scalars()) == graph.film_ids(*ALL)
