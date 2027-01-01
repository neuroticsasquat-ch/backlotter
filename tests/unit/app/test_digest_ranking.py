"""The digest's pure functions (NEU-1460, NEU-1462, NEU-1528, NEU-1529, NEU-1530): how the lines a
batch's reaches deliver are laid out — the daily as timeline days, the weekly by entry; follow
blocks, update groups, film and entity rows — how films rank for the subject, what
the subject and preheader say, which day the daily carries the slate, how the slate nests as the
calendar does, and which marker a slate row wears.

Hand-built lines throughout — none of this touches the database, which is the point of the
functions being pure. `test_digest_sender.py` proves the loader feeds them what they expect."""

from datetime import UTC, date, datetime, timedelta
from typing import cast
from uuid import UUID, uuid4

import pytest

from upmovies.app.services.digest_sender import (
    DAY_LINE_ORDER,
    DIGEST_BEAT_LABELS,
    MAX_DAY_POSTERS,
    TRUST_NOTES,
    UPDATE_GROUP_LABELS,
    UPDATE_GROUPS,
    DigestBatch,
    DigestBeat,
    DigestFilm,
    DigestLine,
    DigestReach,
    DigestRecipient,
    DigestRow,
    DigestSource,
    SlateItem,
    arc_stage_label,
    beat_order_key,
    carries_slate,
    change_from_summary,
    digest_context,
    digest_preheader,
    digest_subject,
    group_blocks,
    group_days,
    group_rows,
    group_slate,
    group_week,
    rank_films,
    short_date,
    slate_films,
    slate_marker,
    update_group_of,
)
from upmovies.config import get_settings
from upmovies.public.dto import CalendarItem

TODAY = date(2026, 9, 24)
T0 = datetime(2026, 9, 22, 9, tzinfo=UTC)

RECIPIENT = DigestRecipient(
    user_id=UUID(int=1),
    email="ada@example.com",
    display_name="Ada",
    deliverable=True,
    entitled=True,
)

_films: dict[str, DigestFilm] = {}


def _film(
    title: str,
    *,
    tmdb_id: int | None = None,
    poster: bool = True,
    popularity: float | None = None,
) -> DigestFilm:
    """One `DigestFilm` per title, so two beats on "Heat 2" are on the same film. A test that
    needs a popularity calls this first, before any `_beat` on the title; asking for another
    popularity once the film exists fails rather than being ignored."""
    if title in _films:
        assert popularity is None or _films[title].popularity == popularity, title
    else:
        n = tmdb_id if tmdb_id is not None else len(_films) + 1
        _films[title] = DigestFilm(
            film_id=uuid4(),
            tmdb_id=n,
            title=title,
            film_url=f"https://app.example.test/film/{n}",
            poster_url=f"https://image.test/w154/{n}.jpg" if poster else None,
            parenthetical="2026",
            popularity=popularity,
        )
    return _films[title]


def _beat(
    title: str = "Heat 2",
    event_type: str = "casting",
    *,
    news: bool = False,
    created_at: datetime = T0,
    occurred_at: datetime | None = None,
    confidence: str = "confirmed",
    event_id: UUID | None = None,
    summary: str = "Something happened.",
) -> DigestBeat:
    return DigestBeat(
        notification_id=uuid4(),
        event_id=event_id or uuid4(),
        event_type=event_type,
        created_at=created_at,
        occurred_at=occurred_at or created_at,
        confidence=confidence,
        summary=summary,
        source=DigestSource(name="Variety", url="https://variety.test/a") if news else None,
        news_backed=news,
        film=_film(title),
    )


def _reach(entity_type: str, name: str | None, entity_id: str = "1") -> DigestReach:
    return DigestReach(
        entity_type=entity_type,
        entity_id=entity_id,
        name=name,
        url=None if name is None else f"https://app.example.test/{entity_type}/{entity_id}",
    )


def _title(beat: DigestBeat) -> DigestLine:
    return DigestLine(beat=beat, reach=None)


def _via(reach: DigestReach, beat: DigestBeat) -> DigestLine:
    return DigestLine(beat=beat, reach=reach)


def _calendar(
    title: str = "Dune", *, day: date = TODAY, bucket: str = "wide", tmdb_id: int = 1
) -> CalendarItem:
    return CalendarItem(
        film_ref=f"{tmdb_id}-{title.lower()}",
        film_title=title,
        release_year=day.year,
        poster_path=None,
        release_date=day,
        release_type=bucket,
        director=None,
        stars=[],
        genres=[],
    )


def _slate_item(title: str = "Dune", *, marker=None, **kwargs) -> SlateItem:
    return SlateItem(calendar=_calendar(title, **kwargs), marker=marker)


def _slate(n: int):
    return group_slate(_slate_item(tmdb_id=i) for i in range(n))


def _batch(*lines: DigestLine, slate: int = 0) -> DigestBatch:
    return DigestBatch(recipient=RECIPIENT, lines=lines, unsendable=(), slate=_slate(slate))


def _titles(rows: tuple[DigestRow, ...]) -> list[str]:
    return [row.film.title if row.reach is None else row.reach.headline for row in rows]


@pytest.fixture(autouse=True)
def _fresh_films():
    _films.clear()


# --- the day, block and section tree (FB-18, FB-1) ---------------------------------------


def test_a_daily_lays_each_publication_day_out_newest_first():
    older = _title(_beat("Heat 2", created_at=T0 - timedelta(days=1)))
    newer = _title(_beat("Dune", created_at=T0))

    days = group_days([older, newer])

    assert [d.day for d in days] == [T0.date(), (T0 - timedelta(days=1)).date()]


def test_the_publication_day_is_the_utc_one():
    late_evening_utc = datetime(2026, 9, 22, 23, 30, tzinfo=UTC)

    (day,) = group_days([_title(_beat(created_at=late_evening_utc))])

    assert day.day == date(2026, 9, 22)


# --- the weekly's entries (FB-19) -----------------------------------------------------------


def test_a_weekly_reads_by_entry_one_film_entry_across_the_week():
    """No days: a film's cards from three days are one entry, its lines in publication order —
    not the feed's event order, which would put the older-news casting first."""
    first = _beat("Heat 2", "trailer", created_at=T0 - timedelta(days=3))
    second = _beat("Heat 2", "trailer", created_at=T0 - timedelta(days=1))
    old_news = _beat("Heat 2", "trailer", created_at=T0, occurred_at=T0 - timedelta(days=30))

    week = group_week([_title(old_news), _title(first), _title(second)])

    (films,) = week.blocks
    (film_updates,) = films.groups
    (entry,) = film_updates.rows
    assert entry.beats == (first, second, old_news)


def test_an_entity_with_cards_on_two_films_is_one_entry_with_its_lines_in_publication_order():
    """An entity entry spans its films and days; its lines run as the week went (FB-19), not
    film by film as the daily's entity row does (FB-6)."""
    ada = _reach("person", "Ada", "1")
    zodiac = _beat("Zodiac", "casting", created_at=T0 - timedelta(days=2))
    abyss = _beat("The Abyss", "casting", created_at=T0)

    week = group_week([_via(ada, abyss), _via(ada, zodiac)])

    (people,) = week.blocks
    (cast_crew,) = people.groups
    (entry,) = cast_crew.rows
    assert entry.reach == ada
    assert [b.film.title for b in entry.beats] == ["Zodiac", "The Abyss"]


def test_a_film_with_cards_in_two_groups_is_an_entry_in_both():
    week = group_week(
        [
            _title(_beat("Heat 2", "casting", news=True, created_at=T0 - timedelta(days=2))),
            _title(_beat("Heat 2", "release_date", created_at=T0)),
            _title(_beat("Heat 2", "casting", created_at=T0 - timedelta(days=1))),
        ]
    )

    (films,) = week.blocks
    assert [(g.key, _titles(g.rows)) for g in films.groups] == [
        ("news", ["Heat 2"]),
        ("film", ["Heat 2"]),
        ("cast_crew", ["Heat 2"]),
    ]


def test_film_entries_run_in_film_order_and_entity_entries_by_name():
    """NEU-3069 within the Films block, whatever the beat; FB-6's name order for the entity
    blocks — across every day of the week."""
    _film("Arrival", popularity=4.0)
    _film("Zodiac", popularity=1.0)
    _film("Cobra", popularity=9.0)
    week = group_week(
        [
            _title(_beat("Arrival", "casting", news=True, created_at=T0)),
            _title(_beat("Zodiac", "release_date", news=True, created_at=T0 - timedelta(days=4))),
            _title(_beat("Cobra", "casting", news=True, created_at=T0 - timedelta(days=1))),
            _via(_reach("person", "Zed", "1"), _beat("Heat 2", news=True)),
            _via(
                _reach("person", "Bea", "2"),
                _beat("Heat 2", news=True, created_at=T0 - timedelta(days=5)),
            ),
        ]
    )

    films, people = week.blocks
    assert _titles(films.groups[0].rows) == ["Cobra", "Arrival", "Zodiac"]
    assert _titles(people.groups[0].rows) == ["Bea", "Zed"]


def test_the_week_has_one_poster_strip_in_its_reading_order():
    """NEU-1533: a film with cards on two days is one entry in each update group it touched,
    and one poster, at its first; a People news film follows every Films entry."""
    week = group_week(
        [
            _via(_reach("person", "Ada"), _beat("Zodiac", news=True, created_at=T0)),
            _title(_beat("Arrival", "casting", created_at=T0)),
            _title(_beat("Heat 2", "casting", created_at=T0)),
            _title(_beat("Heat 2", "release_date", created_at=T0 - timedelta(days=3))),
        ]
    )

    assert [film.title for film in week.posters] == ["Heat 2", "Arrival", "Zodiac"]


def test_blocks_come_in_their_fixed_order_and_an_empty_one_is_left_out():
    """FB-1: Films, People, Studios, Franchises — however the lines arrive, and a block with
    nothing in it is silence."""
    lines = [
        _via(_reach("franchise", "Alien"), _beat("Romulus", "collection_attached")),
        _via(_reach("person", "Ada"), _beat("Heat 2", "casting")),
        _title(_beat("Dune", "trailer")),
    ]

    blocks = group_blocks(lines, order=DAY_LINE_ORDER)

    assert [(b.key, b.label) for b in blocks] == [
        ("films", "Films"),
        ("people", "People"),
        ("franchises", "Franchises"),
    ]


def test_each_block_leads_with_in_the_news_then_the_groups_types_pick():
    lines = [
        _title(_beat("Heat 2", "casting", news=False)),
        _title(_beat("Heat 2", "trailer", news=True)),
    ]

    (films,) = group_blocks(lines, order=DAY_LINE_ORDER)

    news, cast_crew = films.groups
    assert (news.key, news.label, news.note) == ("news", "In the news", None)
    assert (cast_crew.key, cast_crew.label, cast_crew.note) == (
        "cast_crew",
        "Cast and crew changes",
        "Listed on TMDB, not verified",
    )
    assert _titles(news.rows) == ["Heat 2"] and _titles(cast_crew.rows) == ["Heat 2"]


def test_a_block_with_only_one_group_has_only_that_group():
    (films,) = group_blocks([_title(_beat(news=True))], order=DAY_LINE_ORDER)

    assert [g.key for g in films.groups] == ["news"]


def test_a_card_two_follows_reached_is_a_line_in_each_of_their_blocks():
    """FB-5: a cancellation reaching a followed director, a followed studio and a title follow
    is a line under all three."""
    cancel = _beat("Cleopatra", "canceled")
    lines = [
        _title(cancel),
        _via(_reach("person", "Denis Villeneuve"), cancel),
        _via(_reach("company", "Legendary"), cancel),
    ]

    blocks = group_blocks(lines, order=DAY_LINE_ORDER)

    assert [b.key for b in blocks] == ["films", "people", "studios"]
    for block in blocks:
        (group,) = block.groups
        assert group.key == "film"
        (row,) = group.rows
        assert row.beats == (cancel,)


# --- rows (FB-3, FB-6) -------------------------------------------------------------------


def test_film_rows_run_in_film_order_whatever_the_beat():
    """Popularity first: a popular film's casting outranks a lesser film's release date, and
    a film with none comes last, where "The Abyss" sorts as "Abyss", ahead of "Cobra"."""
    _film("Popular", popularity=30.0)
    _film("Zed", popularity=2.0)
    rows = group_rows(
        [
            _title(_beat("Cobra", "casting")),
            _title(_beat("The Abyss", "casting")),
            _title(_beat("Zed", "release_date")),
            _title(_beat("Popular", "casting")),
        ],
        order=DAY_LINE_ORDER,
    )

    assert _titles(rows) == ["Popular", "Zed", "The Abyss", "Cobra"]


def test_a_film_keeps_its_place_in_every_group():
    """One film, one place in a day: the order in Film updates and in Cast and crew changes is
    the same, though the rows in each hold different beats."""
    _film("Big", popularity=40.0)
    _film("Small", popularity=1.0)
    (films,) = group_blocks(
        [
            _title(_beat("Small", "release_date")),
            _title(_beat("Small", "casting")),
            _title(_beat("Big", "casting")),
            _title(_beat("Big", "release_date")),
        ],
        order=DAY_LINE_ORDER,
    )

    assert [(g.key, _titles(g.rows)) for g in films.groups] == [
        ("film", ["Big", "Small"]),
        ("cast_crew", ["Big", "Small"]),
    ]


def test_a_film_row_holds_every_beat_of_its_film_in_the_feeds_event_order():
    later = _beat("Heat 2", "casting", occurred_at=T0 + timedelta(hours=2))
    earlier = _beat("Heat 2", "crew_attached", occurred_at=T0)

    (row,) = group_rows([_title(later), _title(earlier)], order=DAY_LINE_ORDER)

    assert row.beats == (earlier, later)


def test_entity_rows_merge_their_films_and_sort_by_name():
    """One row per entity, its lines by film natural title; people by name as written,
    studios as titles sort ("The" ignored)."""
    ada = _reach("person", "ada Lovelace", "1")
    bea = _reach("person", "Bea", "2")
    the_ada = _reach("person", "The Ada", "3")
    heat = _beat("Heat 2")
    abyss = _beat("The Abyss")
    rows = group_rows(
        [_via(the_ada, heat), _via(bea, heat), _via(ada, heat), _via(ada, abyss)],
        order=DAY_LINE_ORDER,
    )

    assert _titles(rows) == ["ada Lovelace", "Bea", "The Ada"]
    assert [b.film.title for b in rows[0].beats] == ["The Abyss", "Heat 2"]

    studios = group_rows(
        [
            _via(_reach("company", "The Weinstein Company", "1"), heat),
            _via(_reach("company", "Universal", "2"), heat),
        ],
        order=DAY_LINE_ORDER,
    )
    assert _titles(studios) == ["Universal", "The Weinstein Company"]


def test_an_entity_rows_lines_stay_in_title_order_whatever_the_films_popularity():
    """D-5 of NEU-3069: film order is for film rows. An entity row's lines run film by film in
    title order, so the popular film does not jump ahead of the lesser one."""
    _film("Aardvark", popularity=0.5)
    _film("Zeppelin", popularity=90.0)
    ada = _reach("person", "Ada")
    (row,) = group_rows(
        [_via(ada, _beat("Zeppelin", "crew_attached")), _via(ada, _beat("Aardvark", "casting"))],
        order=DAY_LINE_ORDER,
    )

    assert [b.film.title for b in row.beats] == ["Aardvark", "Zeppelin"]


def test_an_entity_the_catalog_cannot_name_trails_under_its_fallback_headline():
    rows = group_rows(
        [
            _via(_reach("person", None, "9"), _beat()),
            _via(_reach("person", "Zed", "1"), _beat()),
        ],
        order=DAY_LINE_ORDER,
    )

    assert _titles(rows) == ["Zed", "A person you follow"]
    assert rows[1].reach is not None and rows[1].reach.url is None


# --- update groups (NEU-3082) ----------------------------------------------------------


D1_TABLE = [
    ("news", "In the news", None),
    ("film", "Film updates", "From TMDB"),
    ("cast_crew", "Cast and crew changes", "Listed on TMDB, not verified"),
    ("studio_franchise", "Studio and franchise changes", "Listed on TMDB, not verified"),
    ("other", "Other updates", "Listed on TMDB, not verified"),
]
"""D-1's table as the frontend holds it (`labels.test.ts`'s `DIGEST_UPDATE_GROUPS`). The mail
and the page show the same groups, in the same order, under the same headings and notes (UX-3):
change this copy, that one and both sources together."""

D1_GROUP_OF_TYPE = {
    "now_available": "film",
    "trailer": "film",
    "release_date": "film",
    "production_start": "film",
    "production_wrap": "film",
    "canceled": "film",
    "casting": "cast_crew",
    "cast_removed": "cast_crew",
    "crew_attached": "cast_crew",
    "crew_removed": "cast_crew",
    "company_attached": "studio_franchise",
    "company_removed": "studio_franchise",
    "company_replaced": "studio_franchise",
    "collection_attached": "studio_franchise",
    "collection_removed": "studio_franchise",
}
"""Which group each type is in without a story — `feed-groups.test.ts` holds the same literal."""


def test_the_groups_order_labels_and_notes_are_d1s():
    assert [(g, UPDATE_GROUP_LABELS[g], TRUST_NOTES[g]) for g in UPDATE_GROUPS] == D1_TABLE


@pytest.mark.parametrize(("event_type", "group"), sorted(D1_GROUP_OF_TYPE.items()))
def test_each_type_without_a_story_is_in_d1s_group(event_type: str, group: str):
    assert update_group_of(event_type, news_backed=False) == group


def test_a_covered_card_is_in_the_news_whatever_its_type_and_an_unknown_one_is_other():
    assert update_group_of("casting", news_backed=True) == "news"
    assert update_group_of("first_look", news_backed=False) == "other"
    assert update_group_of("credit_removed", news_backed=False) == "other"


def test_films_use_the_groups_in_their_order_one_row_per_film_per_group():
    """D-2: a film's date change and cancellation are one row in Film updates; its casting a
    row in Cast and crew changes; an unknown type trails in Other updates."""
    beats = [
        _beat("Heat 2", "casting"),
        _beat("Heat 2", "release_date"),
        _beat("Heat 2", "first_look"),
        _beat("Heat 2", "now_available"),
        _beat("Heat 2", "canceled"),
        _beat("Heat 2", "company_attached"),
    ]

    (films,) = group_blocks([_title(b) for b in beats], order=DAY_LINE_ORDER)

    assert [(g.key, g.label) for g in films.groups] == [
        ("film", "Film updates"),
        ("cast_crew", "Cast and crew changes"),
        ("studio_franchise", "Studio and franchise changes"),
        ("other", "Other updates"),
    ]
    assert all(len(g.rows) == 1 for g in films.groups)
    assert {b.event_type for b in films.groups[0].rows[0].beats} == {
        "release_date",
        "now_available",
        "canceled",
    }


def test_entities_use_the_same_groups():
    """D-4: a followed person's role is a cast and crew change and a cancellation a film update;
    an entity with updates in two groups has a row in each."""
    ada = _reach("person", "Ada")
    (people,) = group_blocks(
        [
            _via(ada, _beat("A", "canceled")),
            _via(ada, _beat("B", "crew_removed")),
            _via(ada, _beat("C", "casting")),
            _via(ada, _beat("D", "first_look")),
        ],
        order=DAY_LINE_ORDER,
    )

    assert [(g.key, [b.film.title for b in g.rows[0].beats]) for g in people.groups] == [
        ("film", ["A"]),
        ("cast_crew", ["B", "C"]),
        ("other", ["D"]),
    ]
    assert all(g.rows[0].reach == ada for g in people.groups)


def test_a_followed_studios_change_is_a_studio_and_franchise_change():
    (studios,) = group_blocks(
        [_via(_reach("company", "A24"), _beat("Heat 2", "company_removed"))],
        order=DAY_LINE_ORDER,
    )

    assert [g.label for g in studios.groups] == ["Studio and franchise changes"]


# --- the poster strip (FB-7) -------------------------------------------------------------


def test_the_strip_follows_the_days_reading_order_de_duplicated_and_capped():
    """NEU-1533: each film at its first appearance as the day reads — a Films-block film ahead
    of a People-block news film, Film updates ahead of Cast and crew changes whatever the
    titles, a film reached twice once."""
    _film("No Poster", poster=False)
    ada = _reach("person", "Ada")
    (day,) = group_days(
        [
            _via(ada, _beat("Zodiac", news=True)),
            _title(_beat("Arrival", "casting")),
            _title(_beat("Heat 2", "release_date")),
            _via(ada, _beat("Arrival")),
            _title(_beat("No Poster", "release_date")),
            *(_via(_reach("company", "A24"), _beat(f"Film {n}")) for n in range(10)),
        ]
    )

    titles = [p.title for p in day.posters]
    assert titles[:3] == ["Heat 2", "Arrival", "Zodiac"]
    assert len(titles) == MAX_DAY_POSTERS == len(set(titles))
    assert "No Poster" not in titles


def test_a_day_of_only_entity_rows_still_has_a_strip():
    (day,) = group_days([_via(_reach("company", "A24"), _beat("Heat 2"))])

    assert [p.title for p in day.posters] == ["Heat 2"]


# --- ranking for the subject (DC-7, FB-22) -----------------------------------------------


def test_films_rank_by_their_most_significant_beat_on_the_arc():
    ranked = rank_films(
        [_beat("A casting", "casting"), _beat("B first look", "first_look")]
        + [_beat("Z release", "casting"), _beat("Z release", "release_date")]
    )

    assert [r.film.title for r in ranked] == ["Z release", "A casting", "B first look"]
    assert ranked[0].lead_type == "release_date"


def test_a_stage_tie_is_broken_by_film_order():
    """D-7: significance names the lead film; popularity, not the title, breaks its ties."""
    _film("Aardvark", popularity=0.5)
    _film("Zeppelin", popularity=12.0)

    ranked = rank_films([_beat("Aardvark"), _beat("Zeppelin")])

    assert [r.film.title for r in ranked] == ["Zeppelin", "Aardvark"]


def test_with_no_popularity_a_stage_tie_falls_to_the_title_then_tmdb_id():
    _film("beta", tmdb_id=5)
    _film("Alpha", tmdb_id=9)
    _film("alpha", tmdb_id=2)

    ranked = rank_films([_beat("beta"), _beat("Alpha"), _beat("alpha")])

    assert [(r.film.title, r.film.tmdb_id) for r in ranked] == [
        ("alpha", 2),
        ("Alpha", 9),
        ("beta", 5),
    ]


def test_beats_order_by_publication_then_occurrence_then_id():
    """The weekly's order: `created_at` leads."""
    later_published_earlier_news = _beat(
        created_at=T0 + timedelta(hours=2), occurred_at=T0 - timedelta(days=30)
    )
    first = _beat(created_at=T0, occurred_at=T0)
    same_instant_low = _beat(
        created_at=T0 + timedelta(hours=1), occurred_at=T0, event_id=UUID(int=1)
    )
    same_instant_high = _beat(
        created_at=T0 + timedelta(hours=1), occurred_at=T0, event_id=UUID(int=2)
    )
    same_publish_older_news = _beat(
        created_at=T0 + timedelta(hours=1), occurred_at=T0 - timedelta(days=1)
    )

    ordered = sorted(
        [
            later_published_earlier_news,
            same_instant_high,
            first,
            same_instant_low,
            same_publish_older_news,
        ],
        key=beat_order_key,
    )

    assert ordered == [
        first,
        same_publish_older_news,
        same_instant_low,
        same_instant_high,
        later_published_earlier_news,
    ]


def test_the_short_date_carries_the_year_only_when_it_is_not_the_runs():
    assert short_date(date(2026, 9, 22), today=TODAY) == "22 Sep"
    assert short_date(date(2026, 1, 3), today=TODAY) == "3 Jan"
    assert short_date(date(2025, 9, 22), today=TODAY) == "22 Sep 2025"


def test_the_arc_stage_labels_are_the_frontends():
    stages = ("in_development", "shooting", "wrapped", "released", "canceled")
    assert [arc_stage_label(s) for s in stages] == [
        "In development",
        "Shooting",
        "Wrapped",
        "Released",
        "Canceled",
    ]
    # A stage this map does not know, the retired `announced` included, reads as the first step
    # (NEU-3083).
    assert arc_stage_label("in_production") == "In development"
    assert arc_stage_label("announced") == "In development"


def test_an_announced_update_still_reads_announced():
    """NEU-3083 retires `announced` as a stage only. As an update it is still news, and the
    digest calls it Announced, as the card does."""
    assert DIGEST_BEAT_LABELS["announced"] == "Announced"


# --- subject (DC-7) ----------------------------------------------------------------------


def test_the_subject_names_the_lead_film_and_its_lead_beat():
    assert digest_subject(_batch(_title(_beat("Heat 2", "casting")))) == "Heat 2 — casting"


def test_the_subject_counts_the_other_films_singular_and_plural():
    one_more = _batch(_title(_beat("Heat 2")), _title(_beat("Dune")))
    two_more = _batch(_title(_beat("Heat 2")), _title(_beat("Dune")), _title(_beat("Ran")))

    # A stage tie and no popularity, so film order falls to the title.
    assert digest_subject(one_more) == "Dune — casting, + 1 more film"
    assert digest_subject(two_more) == "Dune — casting, + 2 more films"


def test_the_subject_counts_films_not_rows():
    """A film under two entity rows and a title row is one film (FB-22)."""
    cancel = _beat("Cleopatra", "canceled")
    batch = _batch(
        _title(cancel),
        _via(_reach("person", "Denis"), cancel),
        _via(_reach("company", "Legendary"), cancel),
        _via(_reach("company", "Legendary"), _beat("Heat 2", "company_attached")),
    )

    assert digest_subject(batch) == "Cleopatra — canceled, + 1 more film"
    assert len(batch.item_ids) == 2


def test_the_lead_film_need_not_be_the_first_row():
    """D-7: the subject names the most significant beat; film order alone decides the rows."""
    _film("Blockbuster", popularity=80.0)
    _film("Sleeper", popularity=0.4)
    batch = _batch(
        _title(_beat("Blockbuster", "casting", news=True)),
        _title(_beat("Sleeper", "release_date", news=True)),
    )
    (day,) = group_days(batch.lines)

    assert _titles(day.blocks[0].groups[0].rows) == ["Blockbuster", "Sleeper"]
    assert digest_subject(batch) == "Sleeper — release date, + 1 more film"


def test_a_film_reached_only_through_a_studio_can_lead():
    batch = _batch(
        _title(_beat("Arrival", "casting")),
        _via(_reach("company", "A24"), _beat("Zodiac", "canceled")),
    )

    assert digest_subject(batch) == "Zodiac — canceled, + 1 more film"


def test_a_slate_after_the_lines_stays_out_of_the_subject():
    """D-1543.4: the slate is below the fold; the subject sells what is above it."""
    assert (
        digest_subject(_batch(_title(_beat("Dune: Part Three", "trailer")), slate=2))
        == "Dune: Part Three — new trailer"
    )


def test_a_slate_alone_counts_its_films():
    assert digest_subject(_batch(slate=1)) == "1 film you follow is out this week"
    assert digest_subject(_batch(slate=3)) == "3 films you follow are out this week"


def test_a_film_with_a_theatrical_and_a_home_date_is_one_film_in_the_subject():
    """D-1543.5: distinct films across both kinds, never dates."""
    later = TODAY + timedelta(days=4)
    batch = DigestBatch(
        recipient=RECIPIENT,
        lines=(),
        unsendable=(),
        slate=group_slate(
            (
                _slate_item("Dune", bucket="wide"),
                _slate_item("Dune", day=later, bucket="digital"),
                _slate_item("Zodiac", day=later, bucket="limited", tmdb_id=2),
            )
        ),
    )

    assert digest_subject(batch) == "2 films you follow are out this week"


def test_an_empty_batch_has_no_subject_to_build():
    with pytest.raises(ValueError):
        digest_subject(_batch())


def test_an_empty_batch_has_no_context_either():
    """The loud failure reaches the context builder too, rather than a quiet empty subject."""
    with pytest.raises(ValueError):
        digest_context(_batch(), cadence="weekly", today=TODAY, settings=get_settings())


# --- preheader (DC-10) -------------------------------------------------------------------


def test_the_preheader_for_a_slate_alone_names_up_to_three_films_soonest_first():
    """D-1543.5: `Title (Ddd)` by each film's earliest date in the window; date, then
    theatrical before home, then the bucket's order; a film's first occurrence wins."""
    batch = DigestBatch(
        recipient=RECIPIENT,
        lines=(),
        unsendable=(),
        slate=group_slate(
            (
                _slate_item("Ran", day=TODAY + timedelta(days=6), bucket="wide", tmdb_id=5),
                _slate_item("Zodiac", day=TODAY + timedelta(days=5), bucket="digital", tmdb_id=2),
                _slate_item("Dune", day=TODAY + timedelta(days=1), bucket="digital", tmdb_id=1),
                _slate_item("Heat", day=TODAY + timedelta(days=1), bucket="limited", tmdb_id=3),
                _slate_item("Alien", day=TODAY + timedelta(days=1), bucket="wide", tmdb_id=4),
                _slate_item("Dune", day=TODAY + timedelta(days=6), bucket="wide", tmdb_id=1),
            )
        ),
    )

    assert digest_preheader(batch) == "Alien (Fri), Heat (Fri), Dune (Fri)"
    assert [title for _, title, _ in slate_films(batch.slate)] == [
        "Alien",
        "Heat",
        "Dune",
        "Zodiac",
        "Ran",
    ]


def test_the_preheader_for_a_one_film_slate():
    assert digest_preheader(_batch(slate=1)) == "Dune (Thu)"


def test_the_preheader_names_up_to_two_films_after_the_lead_across_reaches():
    batch = _batch(
        _title(_beat("Heat 2", "casting")),
        _via(_reach("person", "Ada"), _beat("Dune", "trailer")),
        _via(_reach("company", "A24"), _beat("Ran", "announced")),
        _title(_beat("Zodiac", "announced")),
    )

    assert digest_preheader(batch) == "Also: Heat 2 — casting; Ran — announced"


def test_a_slate_after_the_lines_stays_out_of_the_preheader():
    batch = _batch(_title(_beat("Heat 2")), _title(_beat("Dune", "trailer")), slate=1)

    assert digest_preheader(batch) == "Also: Heat 2 — casting"


def test_one_film_has_nothing_to_preview_with_or_without_a_slate():
    assert digest_preheader(_batch(_title(_beat("Heat 2")))) == ""
    assert digest_preheader(_batch(_title(_beat("Heat 2")), slate=2)) == ""


# --- the batch and its context (FB-20, FB-21) --------------------------------------------


def test_nothing_is_capped_and_every_card_is_an_item_once():
    lines = [_title(_beat(f"Film {n:02}")) for n in range(30)]
    shared = _beat("Shared")
    batch = _batch(*lines, _title(shared), _via(_reach("person", "Ada"), shared))

    assert len(batch.item_ids) == 31
    assert batch.has_content


def _context(*lines: DigestLine, cadence: str = "daily") -> dict[str, object]:
    return digest_context(
        _batch(*lines),
        cadence=cadence,  # type: ignore[arg-type]
        today=TODAY,
        settings=get_settings(),
    )


def _days(context: dict[str, object]) -> list[dict]:
    return cast(list[dict], context["days"])


def test_the_context_has_no_lead_no_cap_and_no_following():
    context = _context(_title(_beat()))

    for retired in ("lead", "entries", "overflow", "overflow_line", "timeline_url"):
        assert retired not in context


def test_in_the_news_lines_carry_the_label_and_the_marker_and_their_source():
    context = _context(_title(_beat("Heat 2", "casting", news=True, confidence="rumored")))

    (day,) = _days(context)
    (block,) = day["blocks"]
    (group,) = block["groups"]
    assert (group["label"], group["note"]) == ("In the news", None)
    (row,) = group["rows"]
    assert row["film"]["title"] == "Heat 2" and row["entity"] is None
    (line,) = row["lines"]
    assert line == {
        "prefix": "Casting",
        "unconfirmed": True,
        "film": None,
        "summary": "Something happened.",
        "source": {"name": "Variety", "url": "https://variety.test/a"},
    }


def test_the_other_groups_drop_the_marker_and_keep_the_label_under_other_updates_only():
    """D-6: the trust note speaks for the lines; Other updates' heading names nothing."""
    context = _context(
        _title(_beat("Heat 2", "casting", confidence="rumored")),
        _title(_beat("Heat 2", "first_look", confidence="rumored")),
    )

    (day,) = _days(context)
    cast_crew, other = day["blocks"][0]["groups"]
    assert (cast_crew["label"], cast_crew["note"]) == (
        "Cast and crew changes",
        "Listed on TMDB, not verified",
    )
    assert (other["label"], other["note"]) == ("Other updates", "Listed on TMDB, not verified")
    assert cast_crew["rows"][0]["lines"][0]["prefix"] is None
    assert other["rows"][0]["lines"][0]["prefix"] == "First look"
    for group in (cast_crew, other):
        assert group["rows"][0]["lines"][0]["unconfirmed"] is False


def test_an_entity_line_names_and_links_its_film():
    context = _context(_via(_reach("person", "Ada", "7"), _beat("Heat 2", "casting")))

    (day,) = _days(context)
    (row,) = day["blocks"][0]["groups"][0]["rows"]
    assert row["entity"] == {"name": "Ada", "url": "https://app.example.test/person/7"}
    assert row["film"] is None
    (line,) = row["lines"]
    assert line["film"] == {
        "title": "Heat 2",
        "parenthetical": "2026",
        "url": _film("Heat 2").film_url,
    }


def test_the_daily_omits_the_date_and_the_weekly_keeps_it():
    beat = _beat("Heat 2", "trailer", news=True)

    daily = _context(_title(beat), cadence="daily")
    weekly = _context(_title(beat), cadence="weekly")

    assert daily["week"] is None
    (day,) = _days(daily)
    assert day["heading"] == "Tuesday, September 22, 2026"
    assert day["blocks"][0]["groups"][0]["rows"][0]["lines"][0]["prefix"] == "New trailer"
    assert weekly["days"] == []
    week = cast(dict, weekly["week"])
    assert "heading" not in week
    assert week["blocks"][0]["groups"][0]["rows"][0]["lines"][0]["prefix"] == (
        "22 Sep · New trailer"
    )


def test_an_entity_entrys_lines_each_carry_their_date():
    ada = _reach("person", "Ada", "7")
    context = _context(
        _via(ada, _beat("Zodiac", "casting", created_at=T0 - timedelta(days=2))),
        _via(ada, _beat("Heat 2", "casting", created_at=T0)),
        cadence="weekly",
    )

    week = cast(dict, context["week"])
    (entry,) = week["blocks"][0]["groups"][0]["rows"]
    assert [(line["prefix"], line["film"]["title"]) for line in entry["lines"]] == [
        ("20 Sep", "Zodiac"),
        ("22 Sep", "Heat 2"),
    ]


def test_a_weekly_with_only_a_slate_has_no_week():
    context = digest_context(
        _batch(slate=1), cadence="weekly", today=TODAY, settings=get_settings()
    )

    assert (context["days"], context["week"]) == ([], None)


def test_justwatch_is_credited_on_each_film_row_that_names_providers_and_never_on_an_entity():
    """DC-17 and D-8: the credit sits on the row of the film it applies to, in In the news and
    in Film updates alike; never on an entity row, and never on a row naming no provider."""
    context = _context(
        _title(_beat("Zodiac", "now_available", news=True)),
        _title(_beat("Arrival", "now_available")),
        _title(_beat("Seven", "now_available")),
        _via(_reach("company", "A24"), _beat("Seven", "now_available")),
    )

    (day,) = _days(context)
    films, studios = day["blocks"]
    news, film_updates = films["groups"]
    assert [r["credits_justwatch"] for r in news["rows"]] == [True]
    assert (film_updates["label"], film_updates["note"]) == ("Film updates", "From TMDB")
    assert [r["credits_justwatch"] for r in film_updates["rows"]] == [True, True]
    (studio_group,) = studios["groups"]
    assert studio_group["rows"][0]["credits_justwatch"] is False


# --- the slate day and the slate markers (NEU-1462) --------------------------------------


@pytest.mark.parametrize(
    ("weekday", "today", "expected"),
    [
        ("thursday", date(2026, 9, 24), True),  # a Thursday
        ("thursday", date(2026, 9, 25), False),
        ("friday", date(2026, 9, 25), True),
        ("monday", date(2026, 9, 21), True),
        ("sunday", date(2026, 9, 27), True),
        ("sunday", date(2026, 9, 21), False),
    ],
)
def test_the_daily_carries_the_slate_on_the_slate_weekday_only(weekday, today, expected):
    settings = get_settings().model_copy(update={"slate_weekday": weekday})

    assert carries_slate("daily", today, settings) is expected


@pytest.mark.parametrize("today", [date(2026, 9, 21) + timedelta(days=n) for n in range(7)])
def test_the_weekly_carries_the_slate_whatever_day_it_runs(today):
    """The setting documents the weekly slot's day; it does not gate it (DC-2)."""
    assert carries_slate("weekly", today, get_settings()) is True


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ([], None),
        (["set"], "new"),
        (["moved"], "moved"),
        (["moved", "moved"], "moved"),
        # Set and then moved inside one window: the previous slate had no date at all.
        (["set", "moved"], "new"),
        (["moved", "set"], "new"),
    ],
)
def test_a_slate_marker_is_new_when_any_change_set_the_date_and_moved_otherwise(changes, expected):
    assert slate_marker(changes) == expected


@pytest.mark.parametrize(
    ("summary", "bucket", "expected"),
    [
        ("US: wide release date set to 14 October 2026.", "wide", "set"),
        # NEU-3067 added the colon; cards written before it stay inside the marker window.
        ("US wide release date set to 14 October 2026.", "wide", "set"),
        ("US: wide release date slipped from 1 October 2026 to 14 October 2026.", "wide", "moved"),
        # Another market's "set to" is not the US's, in either spelling.
        ("India: wide release date set to 14 October 2026.", "wide", "moved"),
        ("IN wide release date set to 14 October 2026.", "wide", "moved"),
        (
            "India: wide release date set to 2 October 2026. "
            "US: wide release date moved from 9 October 2026 to 16 October 2026.",
            "wide",
            "moved",
        ),
        ("US wide release date slipped from 1 October 2026 to 14 October 2026.", "wide", "moved"),
        ("US wide release date moved from 14 October 2026 to 1 October 2026.", "wide", "moved"),
        # One card, two markets: each reads its own clause.
        (
            "US limited release date set to 2 October 2026. "
            "US wide release date moved from 9 October 2026 to 16 October 2026.",
            "limited",
            "set",
        ),
        (
            "US limited release date set to 2 October 2026. "
            "US wide release date moved from 9 October 2026 to 16 October 2026.",
            "wide",
            "moved",
        ),
        # An admin-rewritten body, or none at all, is "moved otherwise".
        ("The date is now 14 October.", "wide", "moved"),
        (None, "wide", "moved"),
    ],
)
def test_the_summary_fallback_reads_the_markets_own_verb(summary, bucket, expected):
    assert change_from_summary(summary, bucket) == expected


def test_the_context_carries_each_slate_rows_marker():
    batch = DigestBatch(
        recipient=RECIPIENT,
        lines=(),
        unsendable=(),
        slate=group_slate((_slate_item("A"), _slate_item("B", marker="new"))),
    )

    context = digest_context(batch, cadence="daily", today=TODAY, settings=get_settings())

    (kind,) = cast(list[dict], context["slate"])
    (day,) = kind["days"]
    (bucket,) = day["buckets"]
    assert [f["marker"] for f in bucket["films"]] == [None, "new"]
    assert context["days"] == []


# --- the slate as the my-films calendar (NEU-1530, FB-26) --------------------------------


def test_the_slate_groups_by_kind_then_date_then_bucket_in_the_calendars_order():
    """D-1543.2: In theaters before At home; within a kind, dates soonest first and
    `_calendar_type_rank`'s order within a date — wide, limited — with the rows of one bucket
    in the order the calendar page gave them, not re-sorted."""
    later = TODAY + timedelta(days=3)
    kinds = group_slate(
        (
            _slate_item("Zodiac", day=TODAY, bucket="digital"),
            _slate_item("Edge", day=later, bucket="wide"),
            _slate_item("Casino", day=TODAY, bucket="limited"),
            _slate_item("Blade", day=TODAY, bucket="wide"),
            _slate_item("Arrival", day=TODAY, bucket="wide"),
            _slate_item("Ran", day=later, bucket="digital"),
        )
    )

    assert [(k.kind, k.label) for k in kinds] == [
        ("theatrical", "In theaters"),
        ("home", "At home"),
    ]
    theatrical, home = kinds
    assert [d.day for d in theatrical.days] == [TODAY, later]
    assert [(b.bucket, b.label) for b in theatrical.days[0].buckets] == [
        ("wide", "Wide"),
        ("limited", "Limited"),
    ]
    assert [i.calendar.film_title for i in theatrical.days[0].buckets[0].items] == [
        "Blade",
        "Arrival",
    ]
    assert [d.day for d in home.days] == [TODAY, later]
    assert [[b.bucket for b in d.buckets] for d in home.days] == [["digital"], ["digital"]]
    assert [k.count for k in kinds] == [4, 2]


def test_a_kind_with_nothing_in_the_window_is_omitted():
    (kind,) = group_slate((_slate_item(bucket="digital"),))

    assert kind.kind == "home"
    assert group_slate(()) == ()


def test_a_bucket_no_kind_holds_fails_loudly():
    with pytest.raises(ValueError, match="physical"):
        group_slate((_slate_item(bucket="physical"),))


def test_the_context_heads_theatrical_buckets_and_not_the_home_one():
    """D-1542.3: the home kind has one bucket, which the calendar's home view does not head —
    the label is None so the templates compute nothing."""
    batch = DigestBatch(
        recipient=RECIPIENT,
        lines=(),
        unsendable=(),
        slate=group_slate(
            (_slate_item("Dune", bucket="limited"), _slate_item("Ran", bucket="digital"))
        ),
    )

    context = digest_context(batch, cadence="weekly", today=TODAY, settings=get_settings())

    theatrical, home = cast(list[dict], context["slate"])
    assert (theatrical["kind"], theatrical["label"]) == ("theatrical", "In theaters")
    assert [b["label"] for b in theatrical["days"][0]["buckets"]] == ["Limited"]
    assert (home["kind"], home["label"]) == ("home", "At home")
    assert [b["label"] for b in home["days"][0]["buckets"]] == [None]
    assert context["slate_window_days"] == 7


def test_the_context_carries_the_calendar_rows_fields_and_the_w92_poster():
    item = CalendarItem(
        film_ref="42-dune",
        film_title="Dune",
        release_year=2026,
        poster_path="/dune.jpg",
        release_date=TODAY,
        release_type="wide",
        director="Denis Villeneuve",
        stars=["A", "B", "C"],
        genres=["Drama", "Sci-Fi"],
    )
    settings = get_settings().model_copy(
        update={"public_base_url": "https://app.test/", "tmdb_image_base": "https://img.test/p"}
    )
    batch = DigestBatch(
        recipient=RECIPIENT,
        lines=(),
        unsendable=(),
        slate=group_slate((SlateItem(calendar=item, marker="moved"),)),
    )

    context = digest_context(batch, cadence="weekly", today=TODAY, settings=settings)

    (kind,) = cast(list[dict], context["slate"])
    (film,) = kind["days"][0]["buckets"][0]["films"]
    assert film == {
        "title": "Dune",
        "year": 2026,
        "url": "https://app.test/film/42-dune",
        "poster_url": "https://img.test/p/w92/dune.jpg",
        "director": "Denis Villeneuve",
        "stars": "A · B · C",
        "genres": "Drama · Sci-Fi",
        "marker": "moved",
    }
    assert kind["days"][0]["heading"] == "Thursday, September 24, 2026"
