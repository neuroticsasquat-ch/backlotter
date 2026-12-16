"""`identity>cluster-news` in the app (NEU-3047): the setting and its boot check, the health
band, the pinned prompts, the service client and the rows it sends."""

import hashlib
import json
from datetime import UTC, date, datetime
from uuid import uuid4

import httpx
import pytest
import respx

from tests.unit.test_config import _set_required
from upmovies.config import Settings
from upmovies.link import classifier_health
from upmovies.link.arrangement import (
    ArrangementConfigurationError,
    validate_arrangement_configuration,
)
from upmovies.link.classifier_health import ClassifierTally, hard_breach_error, soft_breach_note
from upmovies.link.cluster import _INSTRUCTIONS, CLUSTER_NEWS_INSTRUCTIONS
from upmovies.link.linker import _RETRIEVAL_INSTRUCTIONS, IDENTITY_LINK_INSTRUCTIONS
from upmovies.link.ml_client import MLServiceClient, MLServiceError
from upmovies.link.premodel import Credit, CreditChange, credits_at, story_row
from upmovies.link.retrieval.index import IndexedFilm
from upmovies.link.retrieval.select import CandidateSet, ScoredCandidate

_CLASSIFIER_ENV = (
    "LINK_CLASSIFIER_REJECT_WARN_LOW",
    "LINK_CLASSIFIER_REJECT_WARN_HIGH",
    "LINK_CLASSIFIER_REJECT_MAX",
    "LINK_CLASSIFIER_HEALTH_MIN_STORIES",
)


def _settings(monkeypatch, **env: str) -> Settings:
    _set_required(monkeypatch)
    for key in ("LINK_ARRANGEMENT", "ML_SERVICE_URL", "LINK_RULE_REJECT_MODE", *_CLASSIFIER_ENV):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings()  # type: ignore[call-arg]


# --- The setting and its boot check --------------------------------------------------------


def test_the_arrangement_defaults_to_today_and_needs_nothing(monkeypatch):
    s = _settings(monkeypatch)
    assert s.link_arrangement == "today"
    assert s.ml_service_url is None
    validate_arrangement_configuration(s)


def test_the_classifier_health_defaults_match_the_module(monkeypatch):
    s = _settings(monkeypatch)
    assert (
        (
            s.link_classifier_reject_warn_low,
            s.link_classifier_reject_warn_high,
            s.link_classifier_reject_max,
            s.link_classifier_health_min_stories,
        )
        == (
            classifier_health.WARN_LOW,
            classifier_health.WARN_HIGH,
            classifier_health.REJECT_MAX,
            classifier_health.MIN_STORIES,
        )
        == (0.30, 0.80, 0.95, 50)
    )


def test_identity_cluster_news_refuses_an_unset_service_url(monkeypatch):
    s = _settings(monkeypatch, LINK_ARRANGEMENT="identity>cluster-news", ML_SERVICE_URL="")
    with pytest.raises(ArrangementConfigurationError, match="ML_SERVICE_URL"):
        validate_arrangement_configuration(s)


def test_identity_cluster_news_refuses_the_reject_rule_on(monkeypatch):
    s = _settings(
        monkeypatch,
        LINK_ARRANGEMENT="identity>cluster-news",
        ML_SERVICE_URL="http://backlotter-ml:8000",
        LINK_RULE_REJECT_MODE="on",
    )
    with pytest.raises(ArrangementConfigurationError, match="LINK_RULE_REJECT_MODE=on"):
        validate_arrangement_configuration(s)


def test_identity_cluster_news_runs_beside_the_rule_in_shadow(monkeypatch):
    s = _settings(
        monkeypatch,
        LINK_ARRANGEMENT="identity>cluster-news",
        ML_SERVICE_URL="http://backlotter-ml:8000",
        LINK_RULE_REJECT_MODE="shadow",
    )
    validate_arrangement_configuration(s)


def test_an_unknown_arrangement_is_refused(monkeypatch):
    with pytest.raises(ValueError):
        _settings(monkeypatch, LINK_ARRANGEMENT="gate>link")


# --- The health band -----------------------------------------------------------------------


def _tally(scored: int, rejected: int) -> ClassifierTally:
    return ClassifierTally(stories_scored=scored, classifier_rejections=rejected)


@pytest.mark.parametrize(
    ("scored", "rejected", "flagged"),
    [(100, 52, False), (100, 29, True), (100, 81, True), (100, 30, False), (49, 1, False)],
)
def test_the_soft_tier(scored, rejected, flagged):
    note = soft_breach_note(_tally(scored, rejected), low=0.30, high=0.80, min_stories=50)
    assert (note is not None) is flagged


@pytest.mark.parametrize(
    ("scored", "rejected", "breach"),
    [(100, 94, False), (100, 95, True), (49, 49, False), (0, 0, False)],
)
def test_the_hard_tier(scored, rejected, breach):
    error = hard_breach_error(_tally(scored, rejected), maximum=0.95, min_stories=50)
    assert (error is not None) is breach


def test_model_checksums_read_the_services_health():
    health = {"models": {"news": {"sha256": "a"}, "ranker": {"sha256": "b"}}}
    assert classifier_health.model_checksums(health) == {
        "news": "a",
        "ranker": "b",
        "tagger": None,
    }
    assert classifier_health.model_checksums(None)["news"] is None


# --- The prompts are the hold-out's (D-3047.10) --------------------------------------------
# The two cluster prompts are the hold-out's plus NEU-3056's off-topic skip, shipped by NEU-3058;
# `test_cluster_extraction.py` pins that taking the skip out again gives the hold-out's digests.


@pytest.mark.parametrize(
    ("text", "digest"),
    [
        (IDENTITY_LINK_INSTRUCTIONS, "0e61878b2b44d675"),
        (CLUSTER_NEWS_INSTRUCTIONS, "fdfd9fe577d1a904"),
        (_RETRIEVAL_INSTRUCTIONS, "15440b7f89dbcc7a"),
        (_INSTRUCTIONS, "e22c9dbcd2d93952"),
    ],
    ids=["identity-link", "cluster-news", "production-link", "production-cluster"],
)
def test_the_prompts_are_the_hold_outs(text, digest):
    """An edit to any of the four is an arrangement nobody scored (NEU-3038)."""
    assert hashlib.sha256(text.encode()).hexdigest()[:16] == digest


# --- The service client ---------------------------------------------------------------------

URL = "http://ml.test"


async def _no_sleep(_: float) -> None:
    return None


@respx.mock
async def test_the_client_retries_a_failing_service_then_answers():
    route = respx.post(f"{URL}/score").mock(
        side_effect=[
            httpx.Response(503),
            httpx.ConnectError("restarting"),
            httpx.Response(
                200,
                json={
                    "stories": [
                        {
                            "id": "s1",
                            "news_score": 0.4,
                            "rejected": False,
                            "spans": ["Dune"],
                            "film_ids": ["f1"],
                            "scores": [0.9],
                        }
                    ],
                    "cpu_seconds": 1.5,
                },
            ),
        ]
    )
    async with MLServiceClient(URL, sleep=_no_sleep) as client:
        reply = await client.score(date(2026, 12, 14), [{"id": "s1"}])
    assert route.call_count == 3
    assert reply.stories["s1"].film_ids == ("f1",)
    assert reply.cpu_seconds == 1.5
    assert json.loads(route.calls[0].request.content)["day"] == "2026-12-14"


@respx.mock
async def test_the_client_fails_loudly_after_its_attempts():
    route = respx.post(f"{URL}/score").mock(return_value=httpx.Response(500))
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    async with MLServiceClient(URL, sleep=sleep) as client:
        with pytest.raises(MLServiceError, match="3 times"):
            await client.score(date(2026, 12, 14), [{"id": "s1"}])
    assert route.call_count == 3
    assert slept == [20.0, 40.0]


@respx.mock
async def test_a_client_that_gave_up_stays_down_for_its_run():
    route = respx.post(f"{URL}/score").mock(return_value=httpx.Response(500))
    async with MLServiceClient(URL, sleep=_no_sleep) as client:
        with pytest.raises(MLServiceError):
            await client.score(date(2026, 12, 14), [{"id": "s1"}])
        with pytest.raises(MLServiceError, match="down this run"):
            await client.score(date(2026, 12, 14), [{"id": "s2"}])
    assert route.call_count == 3


@respx.mock
async def test_a_refused_request_is_not_retried():
    route = respx.post(f"{URL}/score").mock(return_value=httpx.Response(400, json={"error": "x"}))
    async with MLServiceClient(URL, sleep=_no_sleep) as client:
        with pytest.raises(MLServiceError, match="refused"):
            await client.score(date(2026, 12, 14), [{"id": "s1"}])
    assert route.call_count == 1


@respx.mock
async def test_an_unanswered_story_fails_the_call():
    respx.post(f"{URL}/score").mock(return_value=httpx.Response(200, json={"stories": []}))
    async with MLServiceClient(URL, sleep=_no_sleep) as client:
        with pytest.raises(MLServiceError, match="unanswered"):
            await client.score(date(2026, 12, 14), [{"id": "s1"}])


# --- The rows -------------------------------------------------------------------------------


def _film(title: str, **kw) -> IndexedFilm:
    return IndexedFilm(film_id=uuid4(), title=title, original_title=None, titles=(), **kw)


def test_a_row_carries_each_candidates_credit_state():
    dune = _film("Dune Part Three", director="Denis Villeneuve", collection="Dune Collection")
    other = _film("Untitled Sequel")
    candidates = CandidateSet(
        scored=(ScoredCandidate(film=dune, score=0.6), ScoredCandidate(film=other, score=0.2)),
        limit=2,
    )
    credits = {
        dune.film_id: [
            Credit(dune.film_id, 2, "Zendaya", "cast", order=1, character="Chani"),
            Credit(dune.film_id, 1, "Timothee Chalamet", "cast", order=0, character="Paul"),
            Credit(dune.film_id, 3, "Denis Villeneuve", "crew", job="Director"),
            Credit(dune.film_id, 9, "Legendary Pictures", "company"),
        ]
    }
    row = story_row(
        story_id="s1",
        title="Dune Part Three casts a villain",
        dek="",
        candidates=candidates,
        tmdb_by_film={dune.film_id: 42},
        credits_by_film=credits,
    )
    first, second = row["candidates"]
    assert (first["n"], first["tmdb_id"], first["score"]) == (1, 42, 0.6)
    assert [c["name"] for c in first["credits"]["cast"]] == ["Timothee Chalamet", "Zendaya"]
    assert first["credits"]["crew"] == [{"name": "Denis Villeneuve", "job": "Director"}]
    assert first["credits"]["companies"] == ["Legendary Pictures"]
    assert first["credits"]["collection"] == "Dune Collection"
    # A film with no credit is an empty state, never a missing one.
    assert second["credits"] == {
        "cast": [],
        "crew": [],
        "companies": [],
        "collection": None,
    }


def test_credits_rewind_to_the_cut():
    film = uuid4()
    cut = datetime(2026, 12, 10, tzinfo=UTC)
    now = [Credit(film, 1, "Added Later", "cast", order=0)]
    changes = [
        CreditChange(
            film, 1, "Added Later", "cast", None, "added", datetime(2026, 12, 12, tzinfo=UTC)
        ),
        CreditChange(
            film, 2, "Removed Later", "cast", None, "removed", datetime(2026, 12, 11, tzinfo=UTC)
        ),
    ]
    assert [c.name for c in credits_at(now, changes, cut)] == ["Removed Later"]
