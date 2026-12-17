"""Film order (NEU-3069) is one order: the grouped feed, the timeline's title rows and the daily
digest list a day's films alike, in In the news and in every other update group.

The three films are chosen so that popularity, title and significance each give a different
order — so any surface still sorting by one of the other two fails here."""

from datetime import UTC, date, datetime

from sqlalchemy import select

from tests.fixtures.public import ref
from upmovies.app.models import Follow, Notification, User
from upmovies.app.services.digest_sender import render_digest
from upmovies.config import get_settings

DAY = datetime(2026, 9, 17, 9, tzinfo=UTC)
TODAY = date(2026, 9, 18)
"""A Friday, off the default slate weekday, so the daily carries no slate."""

# (title, popularity, news-backed beat). By popularity: Bravo, Charlie, Alpha. By title:
# Alpha, Bravo, Charlie. By significance: Alpha's trailer, Charlie's casting, Bravo's
# announcement.
FILMS = (("Alpha", 1.0, "trailer"), ("Bravo", 50.0, "announced"), ("Charlie", 10.0, "casting"))
FILM_ORDER = ["Bravo", "Charlie", "Alpha"]


def _order(text: str, titles: list[str]) -> list[str]:
    return sorted(titles, key=text.index)


async def test_the_feed_the_timeline_and_the_digest_list_a_days_films_alike(
    session, client, entitled_client, make_film, add_event
):
    user_id = await session.scalar(select(User.id).where(User.email == "entitled@example.com"))
    assert user_id is not None
    films = {}
    for title, popularity, news_type in FILMS:
        film = films[title] = await make_film(
            slug=title.lower(), title=title, popularity=popularity
        )
        session.add(
            Follow(user_id=user_id, entity_type="title", entity_id=str(film.id), source="manual")
        )
        reported = await add_event(
            film=film,
            event_type=news_type,
            summary=f"Reported on {title.lower()}.",
            created_at=DAY,
            sources=({"url": f"https://variety.com/{title.lower()}"},),
        )
        listed = await add_event(
            film=film,
            event_type="casting",
            summary=f"Listed on {title.lower()}.",
            created_at=DAY,
            provenance="catalog",
        )
        for event in (reported, listed):
            session.add(
                Notification(
                    user_id=user_id,
                    event_id=event.id,
                    kind="digest",
                    channel="email",
                    status="queued",
                )
            )
    await session.commit()
    expected = [ref(films[title]) for title in FILM_ORDER]

    feed = (await client.get("/feed/grouped")).json()["items"]
    timeline = (await entitled_client.get("/me/timeline")).json()["items"]
    for items in (feed, timeline):
        for news_backed in (True, False):
            assert [
                i["film_ref"]
                for i in items
                if i["news_backed"] is news_backed and i.get("via") is None
            ] == expected

    envelope = await render_digest(session, user_id, "daily", TODAY, get_settings())
    assert envelope is not None
    text = envelope.text[envelope.text.index("NEW ON YOUR TIMELINE") :]
    in_the_news = text[text.index("In the news") : text.index("Cast and crew changes")]
    cast = text[text.index("Cast and crew changes") :]
    titles = [title for title, _popularity, _type in FILMS]
    assert _order(in_the_news, titles) == FILM_ORDER
    assert _order(cast, titles) == FILM_ORDER
    # The subject still names the most significant beat (D-7), not the first row.
    assert envelope.subject.startswith("Alpha — ")
