"""`GET /me/timeline` (EF-3, D-12): `/feed/grouped` filtered by the user's follows, behind the
entitlement gate (D-39).

The filter is two builders OR-ed by the grouped feed: a **title** follow selects its film, and
a person, studio or franchise follow selects the *cards* in which that entity attaches to or
detaches from a film, plus that film's cancellation. So a test about an entity follow has to
create the card, not just the credit — an attached director with nothing carded reaches nothing,
which is the cutover in one sentence.

Nothing here depends on a film's status or age any more (EF-14): the in-play cut that made these
fixtures date-sensitive was the old person branch's, and it is gone. The cards the sweep writes
are created the way it writes them — `provenance='catalog'`, `confidence='rumored'`, a
normalized name or an id token in `subject_key` — because that is what the delivery half
matches on.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import delete as sa_delete
from sqlalchemy import select

from tests.fixtures.public import ref
from upmovies.app.models import Follow
from upmovies.catalog.ref import company_ref, person_ref
from upmovies.news.models import EventStory, Story, StoryPerson
from upmovies.news.subject_key import (
    collection_subject_token,
    company_subject_token,
    normalize_name,
)

DIRECTOR = 525
DIRECTOR_NAME = "C. Nolan"


@pytest.fixture
def follow(entitled_client):
    """Follow an entity through the real route, so a test's setup exercises the same
    normalisation and existence checks a user's follow button does."""

    async def _follow(entity_type: str, entity_id: str | int) -> None:
        r = await entitled_client.post(
            "/me/follows", json={"entity_type": entity_type, "entity_id": str(entity_id)}
        )
        assert r.status_code in (200, 201), r.json()

    return _follow


@pytest.fixture
def name_in_story(session):
    """Write the resolver's own row (D-24): one person named in the story behind an event.

    `features` carries the extraction-time `event_type` — the beat the person was named in
    connection with — which is half of EF-13's first-association rule: a mention typed
    `casting` on an attach card is an association, and the same mention typed anything else is
    an interview.

    Takes the event rather than the story because that is the direction the timeline reads in,
    and `add_event(sources=...)` is what puts a story there in the first place. `story` names
    one of a card's several stories, for the second-outlet case.
    """

    async def _name(
        event,
        *,
        person_id: int | None,
        path: str,
        name: str = "A Person",
        event_type: str | None = "casting",
        story: Story | None = None,
    ) -> None:
        story_id = (
            story.id
            if story is not None
            else await session.scalar(
                select(EventStory.story_id).where(EventStory.event_id == event.id)
            )
        )
        session.add(
            StoryPerson(
                story_id=story_id,
                person_id=person_id,
                name_as_written=name,
                path=path,
                features={"title_mentioned": None, "event_type": event_type},
                prompt_version="1",
            )
        )
        await session.commit()

    return _name


@pytest.fixture
def second_outlet(session):
    """Another story on a card that already exists — what attaching means (CONTEXT.md
    **Attach**), and what must not produce a second row."""

    async def _attach(event, *, url: str) -> Story:
        story = Story(source="Variety", url=url, title="The same casting")
        session.add(story)
        await session.flush()
        session.add(EventStory(event_id=event.id, story_id=story.id))
        await session.commit()
        return story

    return _attach


@pytest.fixture
def catalog_card(add_event):
    """A card as the sweep writes one: catalog-sourced, `rumored` until quarantine clears, and
    identifying its subject in `subject_key`."""

    async def _card(
        film, *, event_type: str, names: tuple[str, ...] = (), tokens: tuple[str, ...] = (), **kw
    ):
        subject_key = [normalize_name(n) for n in names] + list(tokens)
        kw.setdefault("provenance", "catalog")
        kw.setdefault("confidence", "rumored")
        kw.setdefault("created_at", datetime(2026, 6, 3, tzinfo=UTC))
        return await add_event(
            film=film,
            event_type=event_type,
            subject_key=subject_key or None,
            **kw,
        )

    return _card


# --- the gate ------------------------------------------------------------------------------


async def test_timeline_requires_auth(client):
    r = await client.get("/me/timeline")
    assert r.status_code == 401


async def test_a_free_account_reads_its_timeline(free_client, session, make_film, add_event):
    """FT-2: My feed is free. A free account sees the card of a film it follows."""
    film = await make_film(slug="film-2026")
    await add_event(film=film, summary="a")
    session.add(
        Follow(
            user_id=free_client.user.id,
            entity_type="title",
            entity_id=str(film.id),
            source="manual",
        )
    )
    await session.commit()

    r = await free_client.get("/me/timeline")

    assert r.status_code == 200
    assert [item["film_ref"] for item in r.json()["items"]] == [ref(film)]


async def test_make_live_moves_a_films_cards_onto_the_timeline_and_anothers_off(
    free_client, session, make_film, add_event
):
    """FT-7, FT-8: a dormant follow delivers nothing until it is made live, and the follow that
    goes dormant in its place stops delivering at once. Nothing but `live_at` is written."""
    films = [await make_film(slug=f"film-{n}") for n in range(6)]
    for film in films:
        await add_event(film=film, summary=film.slug)
    made_live = datetime(2026, 10, 1, 12, tzinfo=UTC)
    session.add_all(
        Follow(
            user_id=free_client.user.id,
            entity_type="title",
            entity_id=str(film.id),
            source="manual",
            live_at=made_live + timedelta(days=n),
        )
        for n, film in enumerate(films)
    )
    await session.commit()

    async def on_the_timeline() -> set[str]:
        r = await free_client.get("/me/timeline")
        assert r.status_code == 200, r.text
        return {item["film_ref"] for item in r.json()["items"]}

    # Six follows at a limit of five: the first made live is dormant, the second is next.
    assert await on_the_timeline() == {ref(f) for f in films[1:]}

    r = await free_client.put(f"/me/follows/title/{films[0].id}/live")

    assert r.status_code == 200, r.text
    assert await on_the_timeline() == {ref(films[0])} | {ref(f) for f in films[2:]}


# --- what the follow graph reaches ----------------------------------------------------------


async def test_timeline_of_an_empty_follow_graph_is_empty(entitled_client, make_film, add_event):
    film = await make_film(slug="film-2026")
    await add_event(film=film, summary="a")

    body = (await entitled_client.get("/me/timeline")).json()
    assert body["items"] == []
    assert body["total"] == 0


async def test_following_a_director_shows_their_attachment_and_not_the_films_other_beats(
    entitled_client, make_film, make_person, catalog_card, follow
):
    """The ticket's first case, and the cutover in one test (EF-3). Under D-11 this follow
    reached the film and everything on it; now it reaches the card in which the director joined
    it, and the trailer of the same film on the same day is somebody else's business — the
    film's own followers'."""
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    theirs = await make_film(slug="theirs", title="Theirs")
    someone_elses = await make_film(slug="not-theirs", title="Not Theirs")
    await catalog_card(theirs, event_type="crew_attached", names=(DIRECTOR_NAME,))
    await catalog_card(theirs, event_type="trailer")
    await catalog_card(someone_elses, event_type="crew_attached", names=("M. Scorsese",))

    await follow("person", DIRECTOR)

    body = (await entitled_client.get("/me/timeline")).json()
    assert [i["film_ref"] for i in body["items"]] == [ref(theirs)]
    assert [i["event_count"] for i in body["items"]] == [1]
    # The scope reaches the event fetch, not just the aggregate: the catalog row ships only the
    # attachment's body, never the unscoped trailer's (NEU-1467).
    assert [i["event_types"] for i in body["items"]] == [["crew_attached"]]
    assert [e["event_type"] for e in body["items"][0]["events"]] == ["crew_attached"]


async def test_a_title_follower_sees_both(
    entitled_client, make_film, make_person, catalog_card, follow
):
    """The other half of the same day: the film's own follower gets the attachment *and* the
    trailer, because a title follow delivers everything about its film."""
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    film = await make_film(slug="theirs", title="Theirs")
    await catalog_card(film, event_type="crew_attached", names=(DIRECTOR_NAME,))
    await catalog_card(film, event_type="trailer")

    await follow("title", film.id)

    body = (await entitled_client.get("/me/timeline")).json()
    assert [i["event_count"] for i in body["items"]] == [2]


@pytest.mark.parametrize(
    "out_of_play",
    [
        pytest.param({"release_date": date(2020, 1, 1), "status": "Released"}, id="released"),
        pytest.param({"status": "Canceled", "release_date": None}, id="canceled"),
    ],
)
async def test_a_person_follow_reaches_an_attachment_whatever_the_films_state(
    entitled_client, make_film, make_person, catalog_card, follow, out_of_play
):
    """D-11 scoped a person follow to films *in play*, because a follow that reached films
    would otherwise flood the timeline with a director's back catalogue. An entity follow
    reaches events instead, one per attachment, so there is nothing left to flood with and no
    bound left to apply (EF-3): somebody joining a cancelled film's crew, or a released film's,
    is still news about them."""
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    film = await make_film(slug="old", **out_of_play)
    await catalog_card(film, event_type="casting", names=(DIRECTOR_NAME,))

    await follow("person", DIRECTOR)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(film)]


async def test_a_title_follow_reaches_a_released_film(
    entitled_client, make_film, add_event, follow
):
    # Following a title is a request for that specific film, whatever state it is in (EF-14).
    film = await make_film(slug="released", status="Released", release_date=date(2020, 1, 1))
    await add_event(film=film, summary="a")

    await follow("title", film.id)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(film)]


async def test_a_company_follow_reaches_its_attachment_cards_and_nothing_else(
    entitled_client, session, make_film, attach_companies, catalog_card, follow
):
    """The studio half of EF-3, over the id tokens NEU-1433's cards carry. The company is
    attached to both films and only one of them carded it; the release-date beat on the carded
    film is the control.

    The second join row is written directly because `attach_companies` inserts the company
    itself, and this is one company on two films."""
    from upmovies.catalog.models import FilmProductionCompany

    theirs = await make_film(slug="theirs", title="Theirs")
    quiet = await make_film(slug="quiet", title="Quiet")
    await attach_companies(theirs, [(508, "Regency")])
    session.add(FilmProductionCompany(film_id=quiet.id, company_id=508))
    await session.commit()
    await catalog_card(theirs, event_type="company_attached", tokens=(company_subject_token(508),))
    await catalog_card(theirs, event_type="release_date")
    await catalog_card(quiet, event_type="trailer")

    await follow("company", 508)

    body = (await entitled_client.get("/me/timeline")).json()
    assert [i["film_ref"] for i in body["items"]] == [ref(theirs)]
    assert [i["event_types"] for i in body["items"]] == [["company_attached"]]


async def test_a_company_follow_reaches_a_released_films_card(
    entitled_client, make_film, attach_companies, catalog_card, follow
):
    # No window on the event half, as for a person follow: a studio joining a re-release is
    # still the studio's news.
    film = await make_film(slug="released", status="Released", release_date=date(2020, 1, 1))
    await attach_companies(film, [(508, "Regency")])
    await catalog_card(film, event_type="company_attached", tokens=(company_subject_token(508),))

    await follow("company", 508)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(film)]


async def test_a_franchise_follow_reaches_its_collection_cards(
    entitled_client, make_film, add_event, make_collection, catalog_card, follow
):
    """The franchise half: the follow says `franchise`, the token says `collection` (CONTEXT.md
    **Franchise**). A film already sitting in the collection with nothing carded reaches
    nobody — being in a franchise is not news, joining one is."""
    await make_collection(id=10, name="A Collection")
    joined = await make_film(slug="joined", title="Joined", collection_id=10)
    already_in = await make_film(slug="already-in", title="Already In", collection_id=10)
    await catalog_card(
        joined, event_type="collection_attached", tokens=(collection_subject_token(10),)
    )
    await add_event(film=already_in, summary="a trailer", event_type="trailer")

    await follow("franchise", 10)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(joined)]


async def test_a_cancellation_reaches_a_company_follower(
    entitled_client, make_film, attach_companies, catalog_card, follow
):
    """The ticket's fifth case (EF-6). The `canceled` card carries no `subject_key` at all, so
    its branch asks who is *currently attached* to the film — which is why a studio follower
    hears that a film they are on has been called off."""
    film = await make_film(slug="called-off", title="Called Off")
    await attach_companies(film, [(508, "Regency")])
    await catalog_card(film, event_type="canceled", confidence="confirmed")

    await follow("company", 508)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(film)]
    assert [i["event_types"] for i in items] == [["canceled"]]


@pytest.mark.parametrize(
    "credit",
    [
        pytest.param({"credit_order": 39}, id="40th-billed cast"),
        pytest.param({"credit_order": None}, id="unbilled cast"),
    ],
)
async def test_a_cancellation_reaches_a_person_follower_at_any_credit(
    entitled_client, make_film, attach_credits, catalog_card, follow, credit
):
    """A follow is binary (EF-1), so "attached" means any credit — the rows the retired tiers
    declined are exactly the ones to check."""
    film = await make_film(slug="called-off", title="Called Off")
    await attach_credits(film, cast=[{"id": DIRECTOR, "name": DIRECTOR_NAME, **credit}])
    await catalog_card(film, event_type="canceled", confidence="confirmed")

    await follow("person", DIRECTOR)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(film)]


async def test_a_film_reached_by_title_and_director_is_a_row_per_reach(
    entitled_client, make_film, make_person, catalog_card, follow
):
    """FB-13, ADR-0022: a timeline row is (reach, film, day, section). The title row is the
    film's whole day, exactly its feed row; the director's row holds only the card the director
    reached the user through. Both carry the attachment (FB-5), and each row's `event_types` is
    its own events'."""
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    film = await make_film(slug="both", title="Both")
    await catalog_card(film, event_type="crew_attached", names=(DIRECTOR_NAME,))
    await catalog_card(film, event_type="trailer")

    await follow("person", DIRECTOR)
    await follow("title", film.id)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(film), ref(film)]
    title_row, director_row = items
    assert title_row["via"] is None
    assert director_row["via"] == {
        "entity_type": "person",
        "entity_id": str(DIRECTOR),
        "name": DIRECTOR_NAME,
        "ref": person_ref(DIRECTOR, DIRECTOR_NAME),
    }
    assert title_row["event_types"] == ["trailer", "crew_attached"]
    assert director_row["event_types"] == ["crew_attached"]
    for row in items:
        assert sorted(row["event_types"]) == sorted({e["event_type"] for e in row["events"]})
        assert row["event_count"] == len(row["events"])


async def test_an_entity_only_film_day_is_one_entity_row(
    entitled_client, make_film, attach_companies, catalog_card, follow
):
    """A film-day nobody follows by title, reached by a studio's attachment: one row, headlined
    by the studio, holding the attachment and nothing else of the film's day."""
    film = await make_film(slug="theirs", title="Theirs")
    await attach_companies(film, [(508, "Regency")])
    await catalog_card(film, event_type="company_attached", tokens=(company_subject_token(508),))
    await catalog_card(film, event_type="release_date")

    await follow("company", 508)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert len(items) == 1
    assert items[0]["via"] == {
        "entity_type": "company",
        "entity_id": "508",
        "name": "Regency",
        "ref": company_ref(508, "Regency"),
    }
    assert [e["event_type"] for e in items[0]["events"]] == ["company_attached"]


async def test_a_cancellation_reaching_two_followed_entities_is_two_rows(
    entitled_client, make_film, attach_companies, attach_credits, catalog_card, follow
):
    """FB-5: one card, two reasons, two rows — person before studio within the day. The director
    is credited twice (writer and director), which `_canceled_pairs` yields once per credit: the
    pairs are de-duplicated, so their row still holds the card once."""
    film = await make_film(slug="called-off", title="Called Off")
    await attach_companies(film, [(508, "Regency")])
    await attach_credits(
        film,
        crew=[
            {"id": DIRECTOR, "name": DIRECTOR_NAME, "job": "Director"},
            {"id": DIRECTOR, "name": DIRECTOR_NAME, "job": "Writer"},
        ],
    )
    await catalog_card(film, event_type="canceled", confidence="confirmed")

    await follow("company", 508)
    await follow("person", DIRECTOR)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [(i["via"]["entity_type"], i["via"]["entity_id"]) for i in items] == [
        ("person", str(DIRECTOR)),
        ("company", "508"),
    ]
    assert [i["event_types"] for i in items] == [["canceled"], ["canceled"]]
    assert [i["event_count"] for i in items] == [1, 1]


async def test_an_entity_the_catalog_cannot_name_ships_with_null_name_and_ref(
    entitled_client, session, make_film, catalog_card
):
    """FB-10: a follow can outlive the entity it names. The row still ships; `name` and `ref`
    are null together. Written directly because the follow route would refuse an id the catalog
    does not hold — the state a purge or an import leaves behind."""
    film = await make_film(slug="theirs", title="Theirs")
    await catalog_card(film, event_type="company_attached", tokens=(company_subject_token(999),))
    session.add(
        Follow(
            user_id=entitled_client.user.id,
            entity_type="company",
            entity_id="999",
            source="manual",
        )
    )
    await session.commit()

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["via"] for i in items] == [
        {"entity_type": "company", "entity_id": "999", "name": None, "ref": None}
    ]


# --- first association: a story mention reaches an entity follower once (EF-13) ---------------


async def test_a_first_association_reaches_the_timeline_without_a_credit(
    entitled_client, make_film, add_event, make_person, follow, name_in_story
):
    """EF-13's whole point: the trades say somebody has signed on to a film they were not on
    before, days before TMDB holds a credit. `catalog.film_credit` is empty here, so nothing
    but the resolved mention can put this card on the timeline — and the story about the
    unrelated film, naming nobody followed, must not."""
    uncredited = await make_film(slug="uncredited", title="Uncredited")
    unrelated = await make_film(slug="unrelated", title="Unrelated")
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    named = await add_event(
        film=uncredited,
        event_type="casting",
        summary="names them",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/a"},),
    )
    await add_event(
        film=unrelated,
        event_type="casting",
        summary="names nobody",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/b"},),
    )
    await name_in_story(named, person_id=DIRECTOR, path="accepted")

    await follow("person", DIRECTOR)

    body = (await entitled_client.get("/me/timeline")).json()
    assert [i["film_ref"] for i in body["items"]] == [ref(uncredited)]
    assert body["total"] == 1


async def test_a_second_outlet_on_the_same_card_adds_no_row(
    entitled_client, make_film, add_event, make_person, follow, name_in_story, second_outlet
):
    """The ticket's third case. The second trade to run the casting *attaches* to the card the
    first one formed, so there is one event — and one row, with one event in it. This is the
    row count that would double if the clause selected mentions rather than first
    associations."""
    film = await make_film(slug="uncredited", title="Uncredited")
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    card = await add_event(
        film=film,
        event_type="casting",
        summary="the scoop",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/a"},),
    )
    await name_in_story(card, person_id=DIRECTOR, path="accepted")
    story = await second_outlet(card, url="https://variety.com/b")
    await name_in_story(card, person_id=DIRECTOR, path="accepted", story=story)

    await follow("person", DIRECTOR)

    body = (await entitled_client.get("/me/timeline")).json()
    assert body["total"] == 1
    assert [i["event_count"] for i in body["items"]] == [1]


async def test_an_interview_mention_adds_nothing(
    entitled_client, make_film, add_event, make_person, follow, name_in_story
):
    """The ticket's fourth case. The person is resolved and the card is an attach card; what
    the mention is not is an attachment — they were named in connection with another beat, so
    their followers hear nothing."""
    film = await make_film(slug="uncredited", title="Uncredited")
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    card = await add_event(
        film=film,
        event_type="casting",
        summary="an interview that mentions the film's casting",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/a"},),
    )
    await name_in_story(card, person_id=DIRECTOR, path="accepted", event_type="other")

    await follow("person", DIRECTOR)

    assert (await entitled_client.get("/me/timeline")).json()["items"] == []


async def test_a_mention_of_somebody_already_credited_adds_nothing(
    entitled_client, make_film, add_event, attach_credits, follow, name_in_story
):
    """The term that does most of the work in production: the director of a film is named in
    every story about it, and none of those namings is news about them joining it."""
    film = await make_film(slug="credited", title="Credited")
    await attach_credits(film, crew=[{"id": DIRECTOR, "name": DIRECTOR_NAME, "job": "Director"}])
    card = await add_event(
        film=film,
        event_type="casting",
        summary="a casting story that names the director too",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/a"},),
    )
    await name_in_story(card, person_id=DIRECTOR, path="accepted")

    await follow("person", DIRECTOR)

    assert (await entitled_client.get("/me/timeline")).json()["items"] == []


async def test_unfollowing_a_film_takes_it_off_the_timeline(
    entitled_client, session, make_film, add_event, follow
):
    """EF-14: the mute that used to silence a film without touching its follow (D-45) is gone
    with the watchlist it corrected, and unfollowing is the whole of the mechanism now. The
    other followed film is untouched — this removes one row, not a user's timeline."""
    dropped = await make_film(slug="dropped", title="Dropped")
    kept = await make_film(slug="kept", title="Kept")
    for film in (dropped, kept):
        await add_event(film=film, summary="a beat", created_at=datetime(2026, 6, 3, tzinfo=UTC))
        await follow("title", str(film.id))

    body = (await entitled_client.get("/me/timeline")).json()
    assert sorted(i["film_ref"] for i in body["items"]) == sorted([ref(kept), ref(dropped)])

    await session.execute(
        sa_delete(Follow).where(
            Follow.user_id == entitled_client.user.id,
            Follow.entity_type == "title",
            Follow.entity_id == str(dropped.id),
        )
    )
    await session.commit()

    body = (await entitled_client.get("/me/timeline")).json()
    assert [i["film_ref"] for i in body["items"]] == [ref(kept)]


async def test_unfollowing_a_film_leaves_its_attachment_cards_for_the_person_follower(
    entitled_client, session, make_film, make_person, catalog_card, follow
):
    """The case the mute used to take with it, now pinned the other way (EF-14, EF-3). This
    card reaches the timeline through the *person*, so the film going off the user's own list
    says nothing about it: they still follow the director, and this is still the director
    signing on to something."""
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    film = await make_film(slug="attached", title="Attached")
    await catalog_card(film, event_type="casting", names=(DIRECTOR_NAME,))
    await follow("person", DIRECTOR)
    await follow("title", str(film.id))

    assert (await entitled_client.get("/me/timeline")).json()["total"] == 1

    await session.execute(
        sa_delete(Follow).where(
            Follow.user_id == entitled_client.user.id,
            Follow.entity_type == "title",
        )
    )
    await session.commit()

    assert (await entitled_client.get("/me/timeline")).json()["total"] == 1


@pytest.mark.parametrize(
    ("path", "person_id", "reaches"),
    [
        pytest.param("accepted", DIRECTOR, True, id="accepted"),
        pytest.param("tiebreak", DIRECTOR, True, id="tiebreak the resolve stage decided"),
        pytest.param("tiebreak", None, False, id="tiebreak nobody named"),
        pytest.param("unlinked", DIRECTOR, False, id="unlinked"),
        pytest.param("not_in_tmdb", None, False, id="not_in_tmdb"),
    ],
)
async def test_only_a_resolved_path_matches_a_person_follow(
    entitled_client,
    make_film,
    add_event,
    make_person,
    follow,
    name_in_story,
    path,
    person_id,
    reaches,
):
    # D-25: `unlinked` and `not_in_tmdb` mentions never match a follow. `tiebreak` does, because
    # a mention the resolve stage decided inside the ambiguous band keeps its route and names a
    # person (D-22); an undecided one carries `person_id` NULL and matches nothing.
    #
    # The `unlinked` row is given a person id it would never be written with, so that the rule
    # under test is the *path* and not the null — the one arrangement that tells the two apart.
    film = await make_film(slug="uncredited", title="Uncredited")
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    event = await add_event(
        film=film,
        event_type="casting",
        summary="a mention",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/a"},),
    )
    await name_in_story(event, person_id=person_id, path=path)

    await follow("person", DIRECTOR)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == ([ref(film)] if reaches else [])


async def test_an_attachment_ships_its_own_event_and_not_the_films_others(
    entitled_client, make_film, make_person, add_event, follow, name_in_story
):
    # The scope the event half has to keep: an attachment makes *that event* timeline-worthy,
    # not everything that film did that day. Story-formed cards here, so the day's events are
    # shipped in full and the assertion can read the summaries rather than the beat names.
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    film = await make_film(slug="uncredited", title="Uncredited")
    named = await add_event(
        film=film,
        event_type="casting",
        summary="names them",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/a"},),
    )
    await add_event(
        film=film,
        event_type="trailer",
        summary="names nobody",
        created_at=datetime(2026, 6, 3, tzinfo=UTC),
        sources=({"url": "https://deadline.com/b"},),
    )
    await name_in_story(named, person_id=DIRECTOR, path="accepted")

    await follow("person", DIRECTOR)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["event_count"] for i in items] == [1]
    assert [e["summary"] for i in items for e in i["events"]] == ["names them"]


async def test_a_followed_film_still_ships_every_event_of_its_day(
    entitled_client, make_film, add_event, follow
):
    # The mirror of the test above, and what the OR must not cost: a film that matched on the
    # *film* branch ships its whole day, attachments or no attachments.
    film = await make_film(slug="followed", title="Followed")
    for event_type in ("casting", "trailer"):
        await add_event(
            film=film,
            event_type=event_type,
            summary=f"a {event_type}",
            created_at=datetime(2026, 6, 3, tzinfo=UTC),
            sources=({"url": f"https://deadline.com/{event_type}"},),
        )

    await follow("title", film.id)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["event_count"] for i in items] == [2]


async def test_an_attachment_adds_its_day_to_the_timeline(
    entitled_client, make_film, make_person, add_event, catalog_card, follow
):
    # The event scope reaches the day count and the day window, not only the rows inside them: a
    # day whose only qualifying thing was an attachment of a followed person is a page of the
    # timeline, and a day on that same film where nothing of theirs happened is not.
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    followed = await make_film(slug="followed", title="Followed")
    theirs = await make_film(slug="theirs", title="Theirs")
    await add_event(film=followed, summary="mine", created_at=datetime(2026, 6, 1, tzinfo=UTC))
    await catalog_card(
        theirs,
        event_type="casting",
        names=(DIRECTOR_NAME,),
        created_at=datetime(2026, 6, 2, tzinfo=UTC),
    )
    await catalog_card(theirs, event_type="trailer", created_at=datetime(2026, 6, 3, tzinfo=UTC))

    await follow("title", followed.id)
    await follow("person", DIRECTOR)

    body = (await entitled_client.get("/me/timeline?limit=1")).json()
    assert body["total"] == 2
    assert [i["day"] for i in body["items"]] == ["2026-06-02"]

    page_two = (await entitled_client.get("/me/timeline?limit=1&offset=1")).json()
    assert [i["day"] for i in page_two["items"]] == ["2026-06-01"]


async def test_a_card_naming_somebody_elses_followed_person_does_not_reach_this_user(
    entitled_client, make_film, make_person, catalog_card, follow
):
    # The event half is scoped to its own user's follows, like every other branch.
    await make_person(id=DIRECTOR, name=DIRECTOR_NAME)
    await make_person(id=1032, name="M. Scorsese")
    film = await make_film(slug="theirs", title="Theirs")
    await catalog_card(film, event_type="casting", names=("M. Scorsese",))

    await follow("person", DIRECTOR)

    assert (await entitled_client.get("/me/timeline")).json()["items"] == []


# --- same shape as the feed ------------------------------------------------------------------


async def test_timeline_row_is_identical_to_the_feed_row_for_the_same_film(
    client, entitled_client, make_film, add_event, follow
):
    # D-12: the timeline is the grouped feed filtered, not a second DTO. The client swaps one
    # for the other on `/` once `me` resolves, so any divergence shows up as a broken page.
    film = await make_film(slug="film-2026", title="A Film")
    await add_event(
        film=film,
        event_type="trailer",
        summary="a summary",
        created_at=datetime(2026, 6, 3, 12, tzinfo=UTC),
        sources=({"url": "https://deadline.com/x", "title": "A story"},),
    )

    await follow("title", film.id)

    feed = (await client.get("/feed/grouped")).json()
    timeline = (await entitled_client.get("/me/timeline")).json()
    assert timeline == feed
    # The global feed reaches nobody through a follow, and says so (FB-12).
    assert [i["via"] for i in feed["items"]] == [None]


async def test_timeline_hides_the_same_events_the_feed_does(
    entitled_client, make_film, add_event, follow
):
    # The visibility rules are the feed's, unchanged: no summary, no slug, hidden status.
    followed = await make_film(slug="followed", title="Followed")
    await add_event(film=followed, summary=None)

    await follow("title", followed.id)

    assert (await entitled_client.get("/me/timeline")).json()["items"] == []


# --- pagination ------------------------------------------------------------------------------


async def test_timeline_paginates_by_day_within_the_filter(
    entitled_client, make_film, add_event, follow
):
    # `total` and the window count the days the *filtered* set has, not the feed's — a day on
    # which only unfollowed films moved is not a page of the timeline.
    mine = await make_film(slug="mine", title="Mine")
    theirs = await make_film(slug="theirs", title="Theirs")
    for day in (1, 2, 3):
        await add_event(film=mine, summary="m", created_at=datetime(2026, 6, day, tzinfo=UTC))
    await add_event(film=theirs, summary="t", created_at=datetime(2026, 6, 4, tzinfo=UTC))

    await follow("title", mine.id)

    body = (await entitled_client.get("/me/timeline?limit=2")).json()
    assert body["total"] == 3
    assert [i["day"] for i in body["items"]] == ["2026-06-03", "2026-06-02"]

    page_two = (await entitled_client.get("/me/timeline?limit=2&offset=2")).json()
    assert [i["day"] for i in page_two["items"]] == ["2026-06-01"]


async def test_timeline_rejects_out_of_range_pagination(entitled_client):
    assert (await entitled_client.get("/me/timeline?limit=0")).status_code == 422
    assert (await entitled_client.get("/me/timeline?limit=101")).status_code == 422
    assert (await entitled_client.get("/me/timeline?offset=-1")).status_code == 422


# --- one user's follows are not another's ----------------------------------------------------


async def test_the_timeline_is_scoped_to_its_own_user(
    entitled_client, session, make_user, make_film, add_event, follow
):
    from upmovies.app.models import Follow

    other_user = await make_user(email="other@example.com")
    mine = await make_film(slug="mine", title="Mine")
    theirs = await make_film(slug="theirs", title="Theirs")
    await add_event(film=mine, summary="m")
    await add_event(film=theirs, summary="t")

    await follow("title", mine.id)
    session.add(
        Follow(
            user_id=other_user.id,
            entity_type="title",
            entity_id=str(theirs.id),
            source="manual",
        )
    )
    await session.commit()

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    assert [i["film_ref"] for i in items] == [ref(mine)]


async def test_a_rows_stage_reads_the_films_opening_through_either_follow(
    entitled_client,
    session,
    make_film,
    add_release_date,
    attach_companies,
    catalog_card,
    follow,
):
    """NEU-3064, on both of the timeline's builders: a title follow's rows and a studio
    follow's rows judge the stage by the film's opening, not its TMDB status alone. A
    `Released` film whose US date is ahead reads Wrapped; a `Post Production` film whose US
    date has passed reads Released."""
    from upmovies.catalog.models import FilmProductionCompany

    now = datetime.now(UTC)
    early = await make_film(slug="early", title="Early", status="Released", release_date=None)
    await add_release_date(film=early, release_type=3, release_date=now + timedelta(days=30))
    opened = await make_film(
        slug="opened", title="Opened", status="Post Production", release_date=None
    )
    await add_release_date(film=opened, release_type=2, release_date=now - timedelta(days=30))
    await attach_companies(early, [(508, "Regency")])
    session.add(FilmProductionCompany(film_id=opened.id, company_id=508))
    await session.commit()
    for film in (early, opened):
        await catalog_card(
            film, event_type="company_attached", tokens=(company_subject_token(508),)
        )
        # The studio card is follower-only (NEU-3066), so the title row needs its own card.
        await catalog_card(film, event_type="release_date")
        await follow("title", film.id)
    await follow("company", 508)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    stages = {(i["film_ref"], i["via"] is None): i["arc_stage"] for i in items}
    assert stages == {
        (ref(early), True): "wrapped",
        (ref(early), False): "wrapped",
        (ref(opened), True): "released",
        (ref(opened), False): "released",
    }


# --- follower-only cards (NEU-3066) ----------------------------------------------------------


@pytest.mark.parametrize("kind", ["company", "franchise"])
@pytest.mark.parametrize(
    "follows",
    [("title",), ("entity",), ("title", "entity")],
    ids=["film-only", "entity-only", "both"],
)
async def test_a_follower_only_card_reaches_only_its_followers(
    entitled_client,
    make_film,
    attach_companies,
    make_collection,
    catalog_card,
    follow,
    kind,
    follows,
):
    """D-2: someone who follows only the film does not get a follower-only studio or franchise
    change; someone who follows the entity does, under that entity; someone who follows both
    gets one line, under the entity. The film's release date is the title follow's control."""
    if kind == "company":
        film = await make_film(slug="dune", title="Dune")
        await attach_companies(film, [(508, "Regency")])
        event_type, token, entity_id = "company_attached", company_subject_token(508), 508
    else:
        await make_collection(id=10, name="A Collection")
        film = await make_film(slug="dune", title="Dune", collection_id=10)
        event_type, token, entity_id = "collection_attached", collection_subject_token(10), 10
    await catalog_card(film, event_type=event_type, tokens=(token,))
    await catalog_card(film, event_type="release_date")
    if "title" in follows:
        await follow("title", film.id)
    if "entity" in follows:
        await follow(kind, entity_id)

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    lines = sorted(
        (
            e["event_type"],
            None if i["via"] is None else (i["via"]["entity_type"], i["via"]["entity_id"]),
        )
        for i in items
        for e in i["events"]
    )

    expected = []
    if "title" in follows:
        expected.append(("release_date", None))
    if "entity" in follows:
        expected.append((event_type, (kind, str(entity_id))))
    assert lines == sorted(expected)


async def test_a_reported_studio_joining_reaches_a_title_follower(
    entitled_client, make_film, add_event, follow
):
    """The other side of D-2: once a trade reports it, it is the film's news."""
    film = await make_film(slug="dune", title="Dune")
    await add_event(
        film=film,
        event_type="company_attached",
        subject_key=[company_subject_token(508)],
        sources=({"url": "https://deadline.com/joins"},),
    )
    await follow("title", film.id)

    (item,) = (await entitled_client.get("/me/timeline")).json()["items"]
    assert item["via"] is None
    assert item["news_backed"] is True
    assert item["event_types"] == ["company_attached"]


async def test_a_title_row_links_a_retraction_only_when_everyone_can_see_it(
    entitled_client, make_film, add_event, follow
):
    """D-5 on My feed's title rows: a reported studio joining that a follower-only removal
    corrected keeps its mark and loses its link."""
    film = await make_film(slug="dune", title="Dune")
    removal = await add_event(
        film=film,
        event_type="company_removed",
        provenance="catalog",
        subject_key=[company_subject_token(508)],
    )
    await add_event(
        film=film,
        event_type="company_attached",
        subject_key=[company_subject_token(508)],
        status="superseded",
        superseded_by=removal.id,
        sources=({"url": "https://deadline.com/joins"},),
    )
    await follow("title", film.id)

    (item,) = (await entitled_client.get("/me/timeline")).json()["items"]
    (attachment,) = item["events"]
    assert attachment["status"] == "superseded"
    assert attachment["superseded_by"] is None


@pytest.mark.parametrize(
    "follows",
    [("title",), ("arrived",), ("left",), ("arrived", "left")],
    ids=["film-only", "arrived-only", "left-only", "both-studios"],
)
async def test_a_company_swap_reaches_both_studios_followers_and_not_the_film_s(
    entitled_client, make_film, attach_companies, make_company, catalog_card, follow, follows
):
    """NEU-3076 D-5: a swap card is follower-only and names two studios. Each studio's
    follower gets it under that studio; someone following both gets it under each, as any card
    naming two followed studios does (ADR-0022); someone following only the film does not."""
    film = await make_film(slug="dune", title="Dune")
    await attach_companies(film, [(508, "Regency")])
    await make_company(id=509, name="Platt")  # left the film, so no live row
    await catalog_card(
        film,
        event_type="company_replaced",
        tokens=(company_subject_token(508), company_subject_token(509), "company_left:509"),
    )
    await catalog_card(film, event_type="release_date")
    studios = {"arrived": 508, "left": 509}
    for kind in follows:
        if kind == "title":
            await follow("title", film.id)
        else:
            await follow("company", studios[kind])

    items = (await entitled_client.get("/me/timeline")).json()["items"]
    lines = sorted(
        (
            e["event_type"],
            None if i["via"] is None else (i["via"]["entity_type"], i["via"]["entity_id"]),
        )
        for i in items
        for e in i["events"]
    )

    expected = [
        ("release_date", None)
        if kind == "title"
        else ("company_replaced", ("company", str(studios[kind])))
        for kind in follows
    ]
    assert lines == sorted(expected)
