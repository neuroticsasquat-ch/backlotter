"""The one-off delete of the historical Google News stories (NEU-2682, AF-15).

It runs against production once and is not reversible, so what matters is the blast radius:
a dry run touches nothing, `--apply` takes Google stories and their child rows and leaves a
trade-feed story alone, and a Google story still cited by an event stops the whole delete.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select

from scripts.delete_google_stories import delete_google_stories, run
from upmovies.catalog.models import Film
from upmovies.news.models import Event, EventStory, Story, StoryEntity, StoryPerson

GOOGLE = "Google News: per-film"
TRADE = "Deadline"


async def _story(session, *, source: str, url: str) -> Story:
    story = Story(
        source=source,
        url=url,
        title="t",
        link_status="rejected",
        fetched_at=datetime.now(UTC),
    )
    session.add(story)
    await session.flush()
    return story


async def _mentions(session, story: Story) -> None:
    session.add(StoryPerson(story_id=story.id, name_as_written="Jane Doe", prompt_version="v1"))
    session.add(
        StoryEntity(story_id=story.id, kind="company", name_as_written="A24", prompt_version="v1")
    )
    await session.flush()


async def _citing_event(session, story: Story) -> Event:
    film = Film(tmdb_id=4242, slug="cited", title="Cited")
    session.add(film)
    await session.flush()
    now = datetime.now(UTC)
    event = Event(
        film_id=film.id,
        event_type="casting",
        confidence="confirmed",
        occurred_at=now,
        updated_at=now,
    )
    session.add(event)
    await session.flush()
    session.add(EventStory(event_id=event.id, story_id=story.id))
    await session.flush()
    return event


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_dry_run_reports_the_count_and_deletes_nothing(session, capsys):
    google = await _story(session, source=GOOGLE, url="https://news.google.com/a")
    await _mentions(session, google)
    await _story(session, source=TRADE, url="https://deadline.com/a")

    result = await delete_google_stories(session, apply=False)

    assert result.stories == 1
    assert result.citing_events == []
    assert result.deleted is False
    assert await _count(session, Story) == 2
    assert await _count(session, StoryPerson) == 1
    assert await _count(session, StoryEntity) == 1

    assert await run(session, apply=False) == 0
    out = capsys.readouterr().out
    assert "Google News stories:   1" in out
    assert "events citing them:    0" in out
    assert await _count(session, Story) == 2


async def test_apply_deletes_google_stories_and_their_mentions_only(session, capsys):
    google = await _story(session, source=GOOGLE, url="https://news.google.com/a")
    await _mentions(session, google)
    trade = await _story(session, source=TRADE, url="https://deadline.com/a")
    await _mentions(session, trade)

    assert await run(session, apply=True) == 0

    remaining = (await session.execute(select(Story.id))).scalars().all()
    assert remaining == [trade.id]
    assert (await session.execute(select(StoryPerson.story_id))).scalars().all() == [trade.id]
    assert (await session.execute(select(StoryEntity.story_id))).scalars().all() == [trade.id]
    assert "deleted 1" in capsys.readouterr().out


async def test_apply_refuses_while_an_event_cites_a_google_story(session, capsys):
    google = await _story(session, source=GOOGLE, url="https://news.google.com/a")
    await _story(session, source=GOOGLE, url="https://news.google.com/b")
    event = await _citing_event(session, google)

    # The dry run names the event too, but succeeds: it is how the numbers are taken.
    assert await run(session, apply=False) == 0
    assert str(event.id) in capsys.readouterr().out

    assert await run(session, apply=True) == 1

    assert await _count(session, Story) == 2
    assert await _count(session, EventStory) == 1
    out = capsys.readouterr().out
    assert str(event.id) in out
    assert "cleanup_google_sources.py --apply" in out
