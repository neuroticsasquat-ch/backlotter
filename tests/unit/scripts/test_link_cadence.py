"""The link cadence spike's harness steps and scorer (NEU-3040).

`scripts/replay_arrangement.py --cadence` replays the link and cluster stages hourly or daily,
and `scripts/spike_score.py cadence` scores a cadence beside `daily`
(`docs/specs/NEU-3040-hourly-link-cadence.md`). These pin when a step judges a story, what it
is offered, which rejections the recheck reopens, what is recorded of each step's events, the
figures the measurement doc reports and the switch rule. The replays themselves call models
and are run by hand.
"""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import make_url

from scripts.replay_arrangement import (
    ARRANGEMENTS,
    CallCache,
    LinkVerdict,
    StepInputs,
    StoredVerdict,
    cadence_steps,
    due_stories,
    feeds_by_hour,
    link_verdict_key,
    offered_set,
    parse_args,
    ranking_gaps,
    record_publication,
    replay_days,
    scratch_url,
    should_recheck,
    with_steps,
    without_films_ingested_after,
)
from scripts.spike_score import (
    cadence_month,
    choose_cadence,
    late_films,
    latency_figures,
    latency_hours,
    qualifies,
    summary_share,
    week_windows,
)
from upmovies.link.linker import StoryCandidates
from upmovies.link.retrieval.index import IndexedFilm, build_index
from upmovies.link.retrieval.select import CandidateSet, ScoredCandidate
from upmovies.llm import Prompt
from upmovies.news.models import Story

ARR = ARRANGEMENTS["identity>cluster-news"]
NOV30, DEC1, DEC2 = date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2)


def _t(day: date, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=UTC)


# --- Steps --------------------------------------------------------------------------------


def test_daily_has_one_step_a_day_at_production_s_link_start_as_before():
    started = {NOV30: _t(NOV30, 9, 2)}
    steps = cadence_steps("daily", NOV30, DEC2, started, {})
    assert [(s.at, s.day, s.history_at) for s in steps] == [
        (_t(NOV30, 9, 2), NOV30, _t(NOV30, 9, 2)),
        # A day production ran no link stage: its end, with status read as of today.
        (_t(DEC1, 0) + timedelta(days=1), DEC1, None),
    ]
    assert all(s.cluster and not s.recheck for s in steps)


def test_an_hourly_step_is_at_the_hour_s_feeds_finish_and_the_09_hour_is_the_daily_step():
    feeds = {_t(NOV30, 13): _t(NOV30, 13, 0, 14)}
    steps = cadence_steps("hourly-recheck", NOV30, DEC1, {NOV30: _t(NOV30, 9, 2)}, feeds)
    assert len(steps) == 25  # 24 hours and the closing step
    at = {s.at: s for s in steps}
    assert _t(NOV30, 13, 0, 14) in at and _t(NOV30, 12, 5) in at  # no feeds run: five past
    daily = [s for s in steps if s.daily]
    assert [s.at for s in daily] == [_t(NOV30, 9, 2)] and daily[0].recheck
    assert not any(s.recheck for s in steps if not s.daily)
    assert steps[-1].at == _t(DEC1, 0) and steps[-1].cluster
    assert [s.at for s in steps] == sorted(s.at for s in steps)


def test_link_hourly_clusters_at_the_daily_step_and_the_closing_step_only():
    steps = cadence_steps("link-hourly", NOV30, DEC1, {NOV30: _t(NOV30, 9, 2)}, {})
    assert [s.at for s in steps if s.cluster] == [_t(NOV30, 9, 2), _t(DEC1, 0)]
    assert not any(s.recheck for s in steps)


def test_feeds_by_hour_take_the_latest_finish_of_the_runs_started_in_it():
    nine = _t(NOV30, 9)
    runs = [(nine, _t(NOV30, 9, 0, 2)), (_t(NOV30, 9, 1), _t(NOV30, 9, 1, 3)), (nine, None)]
    assert feeds_by_hour(runs) == {nine: _t(NOV30, 9, 1, 3)}


def test_a_story_fetched_at_13_is_judged_at_13_hourly_and_the_next_day_s_step_daily():
    story = StoredVerdict(
        story_id=uuid4(),
        url="u",
        fetched_at=_t(NOV30, 13, 0, 10),
        published_at=None,
        link_status="linked",
        film_id=uuid4(),
        link_note=None,
        link_confidence=0.9,
        linked_at=_t(DEC1, 9, 3),
    )
    fetched = {story.story_id: story.fetched_at}
    story_days = replay_days([story], NOV30, DEC1)
    feeds = {_t(NOV30, 13): _t(NOV30, 13, 0, 14)}
    hourly = {s.at: s for s in cadence_steps("hourly", NOV30, DEC2, {}, feeds)}
    assert due_stories("hourly", hourly[_t(NOV30, 12, 5)], story_days, fetched) == []
    assert due_stories("hourly", hourly[_t(NOV30, 13, 0, 14)], story_days, fetched) == [
        story.story_id
    ]
    started = {NOV30: _t(NOV30, 9, 2), DEC1: _t(DEC1, 9, 3)}
    first, second = cadence_steps("daily", NOV30, DEC2, started, {})
    assert due_stories("daily", first, story_days, fetched) == []
    assert due_stories("daily", second, story_days, fetched) == [story.story_id]


# --- What a step offers ---------------------------------------------------------------------


def _film(title: str) -> IndexedFilm:
    return IndexedFilm(film_id=uuid4(), title=title, original_title=None, titles=())


def _set(*films: IndexedFilm) -> CandidateSet:
    return CandidateSet(
        scored=tuple(ScoredCandidate(film=f, score=1.0 - i / 10) for i, f in enumerate(films)),
        limit=len(films),
    )


def test_a_film_created_after_a_step_s_instant_is_not_offered_at_it():
    old, late = _film("Old"), _film("Late")
    index = build_index([old, late])
    ingested = {old.film_id: _t(NOV30, 0), late.film_id: _t(NOV30, 14, 30)}
    at_14 = without_films_ingested_after(index, _t(NOV30, 14, 0, 2), ingested)
    assert at_14.film(late.film_id) is None and at_14.film(old.film_id) is not None
    assert without_films_ingested_after(index, _t(NOV30, 15, 0, 2), ingested) is index


def test_the_ranking_is_cut_to_the_offered_films_before_the_top_2_are_taken():
    a, late, c = _film("A"), _film("Late"), _film("C")
    offered = _set(a, c)  # `late` is ranked first but the step's catalog lacks it
    inputs = StepInputs(ranks={"u": [str(late.film_id), str(a.film_id), str(c.film_id)]})
    assert offered_set(ARR, "u", offered, inputs).film_ids == (a.film_id, c.film_id)
    assert ranking_gaps(ARR, "u", offered, inputs) == ["ranked-not-offered"]


def test_an_unranked_film_follows_the_ranked_ones_and_no_ranking_keeps_retrieval_order():
    a, b, new = _film("A"), _film("B"), _film("New")
    offered = _set(new, b, a)
    inputs = StepInputs(ranks={"u": [str(a.film_id)]})
    assert offered_set(ARR, "u", offered, inputs).film_ids == (a.film_id, new.film_id)
    assert ranking_gaps(ARR, "u", offered, inputs) == ["unranked-offered"]
    assert offered_set(ARR, "v", offered, inputs).film_ids == (new.film_id, b.film_id)
    assert ranking_gaps(ARR, "v", offered, inputs) == ["ranking-missing"]


# --- The recheck (D-3040.2) -------------------------------------------------------------

_VERDICT_AT = _t(NOV30, 13, 0, 14)
_NEW, _OLD = uuid4(), uuid4()
_INGESTED = {_NEW: _t(NOV30, 20), _OLD: _t(NOV30, 1)}


def _verdict(status="rejected", note: str | None = "no-match", decided_by="model") -> LinkVerdict:
    return LinkVerdict(_VERDICT_AT, status, None, note, decided_by)


@pytest.mark.parametrize(
    ("verdict", "offered", "rechecked"),
    [
        (_verdict(), [_OLD, _NEW], True),
        (_verdict(note="no-candidates", decided_by="rule"), [_NEW], True),
        (_verdict(), [_OLD], False),  # its candidates gained no film
        (_verdict(note="news-classifier", decided_by="classifier"), [_NEW], False),
        (_verdict(note="pre-model:news-gate"), [_NEW], False),
        (_verdict(note="rule-reject:franchise", decided_by="rule"), [_NEW], False),
        # Linked by the link call, then rejected by the cluster stage: its link verdict stands.
        (_verdict(status="linked", note=None), [_NEW], False),
    ],
)
def test_the_recheck_reopens_only_a_link_rejection_whose_offered_films_gained_one(
    verdict, offered, rechecked
):
    assert should_recheck(verdict, offered, _INGESTED) is rechecked


# --- What each step published -----------------------------------------------------------


def test_each_event_keeps_its_creating_step_and_each_story_the_step_it_joined_at():
    start = _t(NOV30, 0)
    made, older = uuid4(), uuid4()
    events: dict[str, datetime] = {}
    stories: dict[tuple[str, str], datetime] = {}
    first, second = _t(NOV30, 13), _t(NOV30, 14)
    record_publication(events, stories, [(made, "a", _t(DEC2, 0))], first, start)
    record_publication(
        events,
        stories,
        [
            (made, "a", _t(DEC2, 0)),
            (made, "b", _t(DEC2, 0)),
            (older, "c", _t(NOV30, 0) - timedelta(days=3)),
        ],
        second,
        start,
    )
    rows = [
        {"event_id": str(made), "story_urls": ["a", "b"]},
        {"event_id": str(older), "story_urls": ["c"]},
    ]
    made_row, older_row = with_steps(rows, events, stories)
    assert made_row["created_step"] == first.isoformat()
    assert made_row["story_steps"] == {"a": first.isoformat(), "b": second.isoformat()}
    assert older_row["created_step"] is None
    assert older_row["story_steps"] == {"c": second.isoformat()}


# --- Names and cache keys -----------------------------------------------------------------


def test_two_cadences_of_one_arrangement_get_different_scratch_databases_and_folders():
    source = make_url("postgresql+asyncpg://u@h/upmovies")
    daily = scratch_url(source, ARR.name)
    assert daily.database == "upmovies_replay_identity_cluster_news"  # as before cadences
    hourly = scratch_url(source, ARR.name, "hourly")
    assert hourly.database == "upmovies_replay_identity_cluster_news_hourly"
    assert scratch_url(source, ARR.name, "hourly-recheck").database != hourly.database
    base = ["--arrangement", ARR.name, "--from", "2026-11-30", "--to", "2026-12-07"]
    assert parse_args(base).out == Path("replays/identity>cluster-news_2026-11-30_2026-12-07")
    assert parse_args([*base, "--cadence", "link-hourly"]).out == Path(
        "replays/identity>cluster-news_link-hourly_2026-11-30_2026-12-07"
    )


def test_an_hourly_cadence_refuses_the_inference_service():
    with pytest.raises(SystemExit):
        parse_args(["--arrangement", ARR.name, "--from", "2026-11-30", "--cadence", "hourly",
                    "--service", "http://x"])  # fmt: skip


def test_daily_s_link_and_cluster_cache_keys_are_those_from_before_cadences():
    """Digests computed on the commit before NEU-3040's changes: the reply cache NEU-3039
    filled still answers `daily`."""
    films = [
        IndexedFilm(film_id=UUID(int=i), title=t, original_title=None, titles=())
        for i, t in ((1, "A"), (2, "B"))
    ]
    cands = CandidateSet(scored=tuple(ScoredCandidate(film=f, score=0.9) for f in films), limit=2)
    story = Story(id=UUID(int=9), url="https://example.com/s", title="t")
    entry = StoryCandidates(story=story, candidates=cands)
    assert (
        link_verdict_key(ARR, "prefix", NOV30, entry, None)
        == "a2975bfc49dc6cfcdf4467b3c22baae0e8dc785f028e96ef5f9a242b330a8b26"
    )
    prompt = Prompt(stable_prefix="p", user="u", max_tokens=8192)
    assert (
        CallCache(Path("/nonexistent")).key("anthropic", "claude-opus-5-5", prompt)
        == "5ba89926b727572f35f0e86ae64ea70534eb6f87d4de163b6733c1dac49509d4"
    )


# --- The scorer's figures ---------------------------------------------------------------


def _event(created: datetime | None, steps: dict[str, datetime], in_replay=True) -> dict:
    return {
        "created_in_replay": in_replay,
        "created_step": created.isoformat() if created else None,
        "story_steps": {u: at.isoformat() for u, at in steps.items()},
    }


def test_latency_runs_from_the_founding_stories_earliest_fetch_to_the_creating_step():
    created = _t(NOV30, 14)
    events = [
        # Founded by a and b; c joined later and does not count.
        _event(created, {"a": created, "b": created, "c": _t(DEC1, 9)}),
        _event(_t(DEC1, 9), {"d": _t(DEC1, 9)}),  # founded on the last day: left out
        _event(None, {"e": created}, in_replay=False),  # created before the window
    ]
    fetched = {"a": _t(NOV30, 13), "b": _t(NOV30, 12), "c": _t(NOV30, 1), "d": _t(DEC1, 8)}
    fetched["e"] = _t(NOV30, 1)
    hours = latency_hours(events, fetched, last_day=_t(DEC1, 0))
    assert hours == [pytest.approx(2 + 5.5 / 60)]
    figures = latency_figures([1.0, 2.0, 3.0, 4.0, 10.0, 11.0, 12.0, 13.0, 14.0, 20.0])
    assert figures["median_hours"] == 10.5 and figures["p90_hours"] == 14.0
    assert latency_figures([])["median_hours"] is None


def test_the_summary_share_counts_events_that_gain_a_story_after_their_creating_step():
    created = _t(NOV30, 14)
    events = [
        _event(created, {"a": created, "b": _t(NOV30, 15)}),
        _event(created, {"c": created}),
        _event(None, {"d": _t(NOV30, 15)}, in_replay=False),
    ]
    assert summary_share(events) == {"events_created": 2, "gain_a_story_later": 1, "share": 0.5}


def _story(url, *, fetched, first_at, first, status, film, rechecked=False) -> dict:
    return {
        "url": url,
        "fetched_at": fetched.isoformat(),
        "first_verdict_at": first_at.isoformat() if first_at else None,
        "first_verdict": first,
        "link_status": status,
        "film_id": film,
        "rechecked": rechecked,
    }


def test_late_films_count_the_stories_judged_before_their_film_and_how_they_ended():
    film, other = str(uuid4()), str(uuid4())
    added = {film: _t(NOV30, 20).isoformat()}
    labels = {u: {"should_publish": True, "film_id": film} for u in "abcde"}
    labels["x"] = {"should_publish": False, "film_id": film}
    model = {"status": "rejected", "film_id": None, "note": "no-match", "decided_by": "model"}
    zero = {"status": "rejected", "film_id": None, "note": "no-candidates", "decided_by": "rule"}
    linked = {"status": "linked", "film_id": other, "note": None, "decided_by": "model"}
    early, late = _t(NOV30, 14), _t(DEC1, 9)
    stories = [
        _story("a", fetched=early, first_at=early, first=model, status="linked", film=film,
               rechecked=True),
        _story("b", fetched=early, first_at=early, first=zero, status="rejected", film=None),
        _story("c", fetched=early, first_at=early, first=linked, status="linked", film=other),
        # Fetched before its film, judged after it entered: not judged before it.
        _story("d", fetched=early, first_at=late, first=model, status="linked", film=film),
        _story("e", fetched=late, first_at=None, first=None, status="pending", film=None),
        _story("x", fetched=early, first_at=early, first=model, status="rejected", film=None),
    ]  # fmt: skip
    assert late_films(stories, labels, added) == {
        "fetched_before_film": 4,
        "judged_before_film": 3,
        "first_verdict": {
            "linked_to_another_film": 1,
            "rejected_link_call": 1,
            "rejected_no_candidates": 1,
        },
        "rechecked": 1,
        "end": {"linked_to_another_film": 1, "lost": 1, "recovered_by_recheck": 1},
    }


def test_the_projection_scales_each_stage_by_uncached_spend_and_summarize_by_events():
    daily = {"cost_usd_uncached": {"link": 0.05, "cluster": 2.0}, "events_created_in_replay": 50}
    hourly = {"cost_usd_uncached": {"link": 0.1, "cluster": 3.0}, "events_created_in_replay": 60}
    month = cadence_month(hourly, daily)
    assert month["link"] == pytest.approx(0.22)
    assert month["cluster"] == pytest.approx(22.875)
    assert month["summarize"] == pytest.approx(0.084)
    assert month["total"] == pytest.approx(0.22 + 22.875 + 0.084)
    assert cadence_month(daily, daily)["total"] == pytest.approx(15.43)


def test_a_four_week_window_is_scored_by_week_and_a_one_week_window_is_not():
    assert week_windows(NOV30, date(2026, 12, 7)) == []
    weeks = week_windows(date(2026, 11, 9), date(2026, 12, 7))
    assert [a for a, _ in weeks] == [date(2026, 11, d) for d in (9, 16, 23, 30)]
    assert weeks[-1][1] == date(2026, 12, 7)


# --- The switch rule (D-3040.3) ----------------------------------------------------------

DAILY = {"f1": 0.70, "recall": 0.65}


def _qualifies(**changes) -> dict:
    args = {"f1": 0.70, "recall": 0.65, "month": 20.0, "latency": 1.5} | changes
    return qualifies(
        {"f1": args["f1"], "recall": args["recall"]}, DAILY, args["month"], args["latency"]
    )


@pytest.mark.parametrize(
    ("changes", "test", "passes"),
    [
        ({"f1": 0.70 - 0.03}, "f1", True),
        ({"f1": 0.70 - 0.0301}, "f1", False),
        ({"f1": 0.70 - 0.0299}, "f1", True),
        ({"recall": 0.65 - 0.03}, "recall", True),
        ({"recall": 0.65 - 0.0301}, "recall", False),
        ({"recall": 0.65 - 0.0299}, "recall", True),
        ({"month": 30.0}, "cost", True),
        ({"month": 30.01}, "cost", False),
        ({"month": 29.99}, "cost", True),
        ({"latency": 2.0}, "latency", True),
        ({"latency": 2.01}, "latency", False),
        ({"latency": 1.99}, "latency", True),
        ({"latency": None}, "latency", False),
    ],
)
def test_each_test_of_the_rule_at_and_either_side_of_its_limit(changes, test, passes):
    result = _qualifies(**changes)
    assert result["tests"][test] is passes
    assert result["qualifies"] is passes


def test_the_qualifier_with_the_higher_last_week_recall_wins_and_a_tie_goes_to_hourly():
    def report(passes: bool, recall: float) -> dict:
        return {"qualifies": passes, "last_week_recall": recall}

    assert choose_cadence({"daily": report(True, 0.9), "hourly": report(False, 0.9)}) is None
    both = {"hourly": report(True, 0.60), "hourly-recheck": report(True, 0.62)}
    assert choose_cadence(both) == "hourly-recheck"
    tie = {"hourly": report(True, 0.62), "hourly-recheck": report(True, 0.62)}
    assert choose_cadence(tie) == "hourly"
    only = {"hourly": report(False, 0.70), "hourly-recheck": report(True, 0.60)}
    assert choose_cadence(only) == "hourly-recheck"
