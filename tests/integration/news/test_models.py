from upmovies.news.models import Story


async def test_story_defaults(session):
    story = Story(
        source="Deadline",
        url="https://deadline.com/some-headline",
        title="Some headline",
    )
    session.add(story)
    await session.commit()
    await session.refresh(story)
    assert story.link_status == "pending"
    assert story.film_id is None
