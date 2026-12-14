"""`LINK_ARRANGEMENT` in the link pipeline (NEU-3047): under `identity>cluster-news` the
inference service rejects first and ranks what it keeps, the link call judges identity alone,
and the cluster stage judges news value; under `today` none of that happens."""

import json

import httpx
import pytest
import respx
from sqlalchemy import select

from tests.integration.link.test_pipeline_retrieval import (
    _catalog,
    _FakeClient,
    _MentionClient,
    _run,
    _run_row,
    _stories,
)
from upmovies.ingest.models import RunClassifierHealth
from upmovies.link.cluster import _INSTRUCTIONS as CLUSTER_INSTRUCTIONS
from upmovies.link.cluster import (
    CLUSTER_NEWS_INSTRUCTIONS,
    CLUSTER_NEWS_PROMPT_VERSION,
    CLUSTER_PROMPT_VERSION,
)
from upmovies.link.linker import IDENTITY_LINK_INSTRUCTIONS
from upmovies.link.ml_client import MLServiceClient
from upmovies.llm import CallResult
from upmovies.news.models import Story, StoryPerson

URL = "http://ml.test"
_MODELS = {
    "news": {"name": "news", "sha256": "a" * 64, "dir": "news-a"},
    "ranker": {"name": "people", "sha256": "b" * 64, "dir": "ranker-b"},
    "tagger": {"name": "gliner", "sha256": "c" * 64, "dir": "tagger-c"},
}


async def _no_sleep(_: float) -> None:
    return None


class _Service:
    """The inference service: rejects any story whose headline says "rumour", scores the rest
    0.5, and ranks each kept story's candidates in reverse, cut to `k`. Records each request."""

    def __init__(self, *, k: int = 2):
        self.k = k
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        answers = []
        for row in body["stories"]:
            rejected = "rumour" in row["title"].lower()
            ranked = [c["film_id"] for c in reversed(row["candidates"])][: self.k]
            answers.append(
                {
                    "id": row["id"],
                    "news_score": 0.01 if rejected else 0.5,
                    "rejected": rejected,
                    "spans": [],
                    "film_ids": [] if rejected else ranked,
                    "scores": [] if rejected else [0.9 - i / 10 for i in range(len(ranked))],
                }
            )
        return httpx.Response(200, json={"stories": answers, "cpu_seconds": 0.1})


class _Recording(_FakeClient):
    """`_FakeClient`, also recording each cluster request, whose reply names one person in the
    first story, so the mention row shows which cluster prompt produced it."""

    def __init__(self):
        super().__init__()
        self.cluster_requests = []

    async def complete_call(self, *, model, prompt, calls):
        if "entity-linking classifier" in prompt.stable_prefix:
            return await super().complete_call(model=model, prompt=prompt, calls=calls)
        self.cluster_requests.append(prompt)
        new_ns = [s["n"] for s in json.loads(prompt.user)["new_stories"]]
        reply = {
            "events": [
                {"existing": None, "type": "trailer", "confidence": "confirmed", "stories": new_ns}
            ],
            "mentions": [{"n": new_ns[0], "name_as_written": "Ana de Armas", "evidence_span": "q"}],
        }
        return calls.record(CallResult(text=json.dumps(reply)))


async def _mention_versions(session) -> set[str]:
    return set((await session.execute(select(StoryPerson.prompt_version))).scalars().all())


def _mock(service: _Service | None = None, *, score: httpx.Response | None = None):
    respx.get(f"{URL}/health").mock(
        return_value=httpx.Response(200, json={"models": _MODELS, "k": 2, "cutoff": 0.05})
    )
    route = respx.post(f"{URL}/score")
    if score is not None:
        return route.mock(return_value=score)
    return route.mock(side_effect=service or _Service())


async def _identity(session, **kwargs):
    async with MLServiceClient(URL, sleep=_no_sleep) as ml:
        return await _run(session, arrangement="identity>cluster-news", ml_client=ml, **kwargs)


async def _classifier_health(session, run_id) -> RunClassifierHealth | None:
    return (
        await session.execute(
            select(RunClassifierHealth).where(RunClassifierHealth.run_id == run_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one_or_none()


_STORIES = {
    "https://e/hit": "Runner wraps filming",
    "https://e/rumour": "Runner rumour spreads",
}


class TestIdentityClusterNews:
    @respx.mock
    async def test_the_classifier_rejects_first_and_the_rest_are_judged_on_identity(self, session):
        films = await _catalog(session, films={1: "Runner"}, stories=_STORIES)
        service = _Service()
        _mock(service)
        client = _Recording()

        run_id = await _identity(session, client=client)

        rows = await _stories(session)
        hit, rumour = rows["https://e/hit"], rows["https://e/rumour"]
        assert (hit.link_status, hit.film_id, hit.link_decided_by, hit.link_basis) == (
            "linked",
            films["Runner"].id,
            "model",
            "identity",
        )
        assert (rumour.link_status, rumour.link_decided_by, rumour.link_note) == (
            "rejected",
            "classifier",
            "news-classifier",
        )
        assert rumour.link_basis is None
        assert (hit.news_score, rumour.news_score) == (0.5, 0.01)
        # One request for the batch; the rejected story never reaches the model.
        assert [len(r["stories"]) for r in service.requests] == [2]
        (link,) = client.link_requests
        assert IDENTITY_LINK_INSTRUCTIONS in link.stable_prefix
        assert [s["title"] for s in json.loads(link.user)["stories"]] == ["Runner wraps filming"]
        (cluster,) = client.cluster_requests
        assert CLUSTER_NEWS_INSTRUCTIONS in cluster.stable_prefix
        assert await _mention_versions(session) == {CLUSTER_NEWS_PROMPT_VERSION}

        run = await _run_row(session, run_id)
        assert run.status == "succeeded"
        # A classifier rejection is not processed work, as a zero-candidate one is not.
        health = await _classifier_health(session, run_id)
        assert health is not None
        assert (health.stories_scored, health.classifier_rejections) == (2, 1)
        assert (
            health.news_model_sha256,
            health.ranker_model_sha256,
            health.tagger_model_sha256,
        ) == ("a" * 64, "b" * 64, "c" * 64)

    @respx.mock
    async def test_the_link_call_sees_the_rankers_top_k_in_its_order(self, session):
        await _catalog(
            session,
            films={1: "Runner", 2: "Runner Returns", 3: "Runner Forever"},
            stories={"https://e/hit": "Runner, Runner Returns and Runner Forever wrap filming"},
        )
        service = _Service(k=2)
        _mock(service)
        client = _Recording()

        await _identity(session, client=client)

        (sent,) = service.requests[0]["stories"]
        retrieved = [c["title"] for c in sent["candidates"]]
        assert len(retrieved) >= 3, retrieved
        (link,) = client.link_requests
        (story,) = json.loads(link.user)["stories"]
        offered = [c["title"] for c in story["candidates"]]
        assert offered == list(reversed(retrieved))[:2]
        assert [c["n"] for c in story["candidates"]] == [1, 2]

    @respx.mock
    async def test_an_outage_leaves_the_stories_pending_and_fails_the_run(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_STORIES)
        route = _mock(score=httpx.Response(503))
        client = _Recording()

        run_id = await _identity(session, client=client)

        assert route.call_count == 3
        rows = await _stories(session)
        assert {s.link_status for s in rows.values()} == {"pending"}
        assert {s.news_score for s in rows.values()} == {None}
        assert client.link_requests == []
        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.items_failed == 2

    @respx.mock
    async def test_a_hard_breach_fails_the_run(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/a": "Runner rumour one", "https://e/b": "Runner rumour two"},
        )
        _mock()

        run_id = await _identity(
            session, classifier_reject_max=0.9, classifier_health_min_stories=2
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error and run.error.startswith("classifier rejected")
        health = await _classifier_health(session, run_id)
        assert health is not None and health.classifier_rejections == 2

    @respx.mock
    async def test_a_soft_breach_is_noted_and_the_run_succeeds(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_STORIES)
        _mock()

        run_id = await _identity(session, classifier_warn_low=0.6, classifier_health_min_stories=2)

        run = await _run_row(session, run_id)
        assert run.status == "succeeded"
        assert run.detail and "classifier" in run.detail
        health = await _classifier_health(session, run_id)
        assert health is not None and health.soft_breach

    @respx.mock
    async def test_shadow_verdicts_are_stored_only_on_kept_stories(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_STORIES)
        _mock()

        await _identity(session, client=_MentionClient(), rule_reject_mode="shadow")

        rows = await _stories(session)
        assert rows["https://e/hit"].link_rule is not None
        assert rows["https://e/rumour"].link_rule is None

    async def test_the_arrangement_without_a_client_is_refused(self, session):
        with pytest.raises(ValueError, match="inference service"):
            await _run(session, arrangement="identity>cluster-news")


class TestToday:
    @respx.mock
    async def test_today_calls_no_service_and_judges_both_in_the_link_call(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_STORIES)
        health = respx.get(f"{URL}/health")
        score = respx.post(f"{URL}/score")
        client = _Recording()

        async with MLServiceClient(URL, sleep=_no_sleep) as ml:
            run_id = await _run(session, client=client, ml_client=ml)

        assert not health.called and not score.called
        rows = await _stories(session)
        assert {s.link_basis for s in rows.values()} == {"identity+news"}
        assert {s.news_score for s in rows.values()} == {None}
        (link,) = client.link_requests
        assert IDENTITY_LINK_INSTRUCTIONS not in link.stable_prefix
        (cluster,) = client.cluster_requests
        # The cluster-news prompt starts with production's, so the test is for its absence.
        assert CLUSTER_INSTRUCTIONS in cluster.stable_prefix
        assert CLUSTER_NEWS_INSTRUCTIONS not in cluster.stable_prefix
        assert await _mention_versions(session) == {CLUSTER_PROMPT_VERSION}
        assert await _classifier_health(session, run_id) is None

    async def test_a_story_linked_on_identity_is_clustered_on_news_under_today(self, session):
        """Switching back mid-flight: a story the identity call linked still reaches the
        cluster stage with no news verdict, so the cluster-news prompt judges it."""
        films = await _catalog(session, films={1: "Runner"}, stories={})
        session.add(
            Story(
                source="X",
                url="https://e/carried",
                title="Runner wraps filming",
                link_status="linked",
                film_id=films["Runner"].id,
                link_decided_by="model",
                link_basis="identity",
                raw={"summary": ""},
            )
        )
        await session.commit()
        client = _Recording()

        await _run(session, client=client)

        (cluster,) = client.cluster_requests
        assert CLUSTER_NEWS_INSTRUCTIONS in cluster.stable_prefix
