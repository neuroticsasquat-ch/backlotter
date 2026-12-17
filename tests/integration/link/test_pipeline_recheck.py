"""The hourly cadence's two link-stage changes (NEU-3057, ADR-0036): the daily run's recheck,
which reopens a rejection whose candidates have gained a film, and the health checks' trailing
window, which judges a run too small to judge alone with the link runs before it."""

from datetime import UTC, datetime, timedelta

import respx

from tests.integration.link.test_pipeline_arrangement import _identity, _mock
from tests.integration.link.test_pipeline_retrieval import _catalog, _run, _run_row, _stories
from upmovies.catalog.models import Film
from upmovies.ingest.models import RunClassifierHealth, RunRetrievalHealth
from upmovies.ingest.runs import create_run, finalize_run
from upmovies.news.models import Story

_DECIDED = datetime.now(UTC) - timedelta(days=2)


def _rejected(url: str, title: str, *, note: str, decided_by: str = "model") -> Story:
    """A story rejected two days ago, as the link stage, the classifier or the cluster stage
    leaves one."""
    return Story(
        source="X",
        url=url,
        title=title,
        published_at=_DECIDED - timedelta(hours=1),
        link_status="rejected",
        link_note=note,
        link_decided_by=decided_by,
        linked_at=_DECIDED,
        raw={"summary": ""},
    )


async def _late_film(session, *stories: Story, created_at: datetime | None = None) -> Film:
    """The film "Runner", entered the catalog now unless `created_at` says otherwise, after
    `stories` were judged."""
    film = Film(tmdb_id=1, title="Runner")
    if created_at is not None:
        film.created_at = created_at
    session.add(film)
    session.add_all(stories)
    await session.commit()
    return film


class TestRecheck:
    async def test_a_link_call_rejection_whose_candidates_gained_a_film_is_reopened_and_linked(
        self, session
    ):
        film = await _late_film(
            session, _rejected("https://e/late", "Runner wraps filming", note="no-match")
        )

        run_id = await _run(session, recheck=True)

        story = (await _stories(session))["https://e/late"]
        assert (story.link_status, story.film_id, story.link_decided_by) == (
            "linked",
            film.id,
            "model",
        )
        assert story.linked_at is not None and story.linked_at > _DECIDED
        assert story.link_reopened is not None
        assert story.link_reopened["films"] == [str(film.id)]
        assert story.link_reopened["verdict"] == {
            "decided_by": "model",
            "decided_at": _DECIDED.isoformat(),
            "note": "no-match",
            "rule": None,
        }
        run = await _run_row(session, run_id)
        assert run.status == "succeeded"
        assert run.detail and "reopened 1 for the recheck" in run.detail

    async def test_a_no_candidates_rejection_is_reopened(self, session):
        await _late_film(
            session,
            _rejected(
                "https://e/none", "Runner wraps filming", note="no-candidates", decided_by="rule"
            ),
        )

        await _run(session, recheck=True)

        story = (await _stories(session))["https://e/none"]
        assert story.link_status == "linked"
        assert story.link_reopened is not None
        assert story.link_reopened["verdict"]["note"] == "no-candidates"

    async def test_other_deciders_rejections_are_left_alone(self, session):
        """A classifier rejection (it does not read the film), a rule's, a cluster-stage
        rejection and a manual unlink each keep their verdict, whatever their candidates gained."""
        await _late_film(
            session,
            _rejected(
                "https://e/classifier",
                "Runner wraps filming",
                note="news-classifier",
                decided_by="classifier",
            ),
            _rejected(
                "https://e/rule",
                "Runner wraps filming",
                note="rule-reject:no-credible-mention",
                decided_by="rule",
            ),
            _rejected("https://e/cluster", "Runner wraps filming", note="off-topic"),
            _rejected("https://e/unlink", "Runner wraps filming", note="manual-unlink"),
        )

        run_id = await _run(session, recheck=True)

        for story in (await _stories(session)).values():
            assert (story.link_status, story.linked_at, story.link_reopened) == (
                "rejected",
                _DECIDED,
                None,
            ), story.url
        run = await _run_row(session, run_id)
        assert run.detail and "reopened 0 for the recheck" in run.detail

    async def test_a_film_older_than_the_verdict_reopens_nothing(self, session):
        await _late_film(
            session,
            _rejected("https://e/old", "Runner wraps filming", note="no-match"),
            created_at=_DECIDED - timedelta(hours=1),
        )

        await _run(session, recheck=True)

        story = (await _stories(session))["https://e/old"]
        assert (story.link_status, story.link_reopened) == ("rejected", None)

    async def test_an_hourly_run_does_not_recheck(self, session):
        await _late_film(
            session, _rejected("https://e/late", "Runner wraps filming", note="no-match")
        )

        run_id = await _run(session)

        story = (await _stories(session))["https://e/late"]
        assert (story.link_status, story.link_reopened) == ("rejected", None)
        run = await _run_row(session, run_id)
        assert run.detail and "reopened" not in run.detail


async def _earlier_run(session, row, *, status: str = "succeeded") -> None:
    """An earlier link run, finalized `status`, with its health row."""
    run_id = await create_run(session, kind="link")
    await finalize_run(session, run_id, status=status)
    row.run_id = run_id
    session.add(row)
    await session.commit()


def _retrieval(stories: int, zero: int) -> RunRetrievalHealth:
    return RunRetrievalHealth(
        stories_retrieved=stories,
        zero_candidate_stories=zero,
        saturated_stories=0,
        mean_candidates=1.0,
    )


def _two_misses(session) -> None:
    session.add(Film(tmdb_id=1, title="Runner"))
    for n, title in enumerate(("Unrelated television coverage", "A games console retrospective")):
        session.add(
            Story(
                source="X",
                url=f"https://e/miss-{n}",
                title=title,
                published_at=datetime.now(UTC) - timedelta(hours=1),
                link_status="pending",
                raw={"summary": ""},
            )
        )


class TestTrailingWindow:
    async def test_a_retrieval_breach_fires_across_several_small_runs(self, session):
        """Two earlier hourly runs of 24 stories, half of them without candidates, and this run's
        two: no run reaches the 50-story minimum alone, and together they breach the ceiling."""
        for _ in range(2):
            await _earlier_run(
                session,
                RunRetrievalHealth(
                    stories_retrieved=24,
                    zero_candidate_stories=12,
                    saturated_stories=0,
                    mean_candidates=1.0,
                ),
            )
        _two_misses(session)
        await session.commit()

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.10, retrieval_health_min_stories=50
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error == (
            "retrieval health breach: 26 of 50 stories had no candidates "
            "(52.0%, over the 10.0% ceiling) (over the last 3 link runs)"
        )

    async def test_the_same_run_alone_is_not_judged(self, session):
        _two_misses(session)
        await session.commit()

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.10, retrieval_health_min_stories=50
        )

        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_a_run_reaching_the_minimum_alone_reads_no_earlier_run(self, session):
        """The daily run's case: judged alone, as before NEU-3057. An earlier run with no
        candidate at all would breach the window if it were read."""
        await _earlier_run(
            session,
            RunRetrievalHealth(
                stories_retrieved=24,
                zero_candidate_stories=24,
                saturated_stories=0,
                mean_candidates=0.0,
            ),
        )
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/a": "Runner wraps filming", "https://e/b": "Runner trailer lands"},
        )

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.10, retrieval_health_min_stories=2
        )

        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_an_earlier_run_outside_the_lookback_does_not_count(self, session):
        await _earlier_run(
            session,
            RunRetrievalHealth(
                stories_retrieved=48,
                zero_candidate_stories=48,
                saturated_stories=0,
                mean_candidates=0.0,
                created_at=datetime.now(UTC) - timedelta(hours=25),
            ),
        )
        _two_misses(session)
        await session.commit()

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.10, retrieval_health_min_stories=50
        )

        assert (await _run_row(session, run_id)).status == "succeeded"

    @respx.mock
    async def test_a_classifier_breach_fires_across_several_small_runs(self, session):
        await _earlier_run(
            session,
            RunClassifierHealth(
                stories_scored=3,
                classifier_rejections=3,
                candidates_retrieved=0,
                candidates_offered=0,
            ),
        )
        session.add(Film(tmdb_id=1, title="Runner"))
        session.add(
            Story(
                source="X",
                url="https://e/rumour",
                title="Runner rumour spreads",
                published_at=datetime.now(UTC) - timedelta(hours=1),
                link_status="pending",
                raw={"summary": ""},
            )
        )
        await session.commit()
        _mock()

        run_id = await _identity(
            session, classifier_reject_max=0.9, classifier_health_min_stories=4
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error == (
            "classifier rejected 4 of 4 scored stories (1.000 >= 0.90): reset the run's "
            "classifier rejections to pending once the service is fixed (AGENTS.md) "
            "(over the last 2 link runs)"
        )

    async def test_the_oldest_row_is_taken_only_in_the_share_the_window_needs(self, session):
        """After the daily run: its 200 healthy stories would bury this hour's collapse whole.
        The window takes 48 of them, so two stories without a candidate are 2 of 50."""
        await _earlier_run(session, _retrieval(200, 0))
        _two_misses(session)
        await session.commit()

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.03, retrieval_health_min_stories=50
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error and run.error.startswith(
            "retrieval health breach: 2 of 50 stories had no candidates"
        )

    async def test_a_failed_runs_row_is_left_out(self, session):
        """Its fault has been reported. Counted again, it would fail every hourly run, and stop
        every summary, until 50 newer stories pushed it out."""
        await _earlier_run(session, _retrieval(48, 48), status="failed")
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/a": "Runner wraps filming", "https://e/b": "Runner trailer lands"},
        )

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.10, retrieval_health_min_stories=50
        )

        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_a_run_that_judged_no_story_is_not_judged(self, session):
        await _earlier_run(session, _retrieval(48, 48))

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.10, retrieval_health_min_stories=10
        )

        assert (await _run_row(session, run_id)).status == "succeeded"
