"""The arrangement replay's pure parts (NEU-3036).

`scripts/replay_arrangement.py` replays a window of production stories through an arrangement
on a scratch database (NEU-3031 spec § *The replay*). These pin the hold-out guard, that the
`today` arrangement is production's values, which days replay with the reject side on, and the
sanity check against production's stored verdicts. The replay itself calls models and is run by
hand.
"""

import dataclasses
import json
import re
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import make_url

from scripts.replay_arrangement import (
    IDENTITY_LINK_INSTRUCTIONS,
    TODAY,
    Arrangement,
    CallCache,
    Credit,
    CreditChange,
    CreditHistory,
    HoldOutRefused,
    StepInputs,
    StoredVerdict,
    Tally,
    check_window,
    compare_verdicts,
    credits_at,
    decisions_by_story,
    gate_verdict_key,
    identity_decision,
    link_by_ranker,
    link_verdict_key,
    load_step_inputs,
    offered_set,
    parse_args,
    parse_gate,
    pre_model_rejection,
    replay_cache,
    replay_days,
    replayed_reply,
    rule_reject_days,
    run_starts,
    scratch_url,
    window_days,
    with_credits_rewound,
    with_people_films,
)
from upmovies.config import Settings
from upmovies.link.cluster import _INSTRUCTIONS as _CLUSTER_INSTRUCTIONS
from upmovies.link.cluster import CLUSTER_NEWS_INSTRUCTIONS
from upmovies.link.linker import StoryCandidates
from upmovies.link.retrieval.index import IndexedFilm, build_index, indexed_film
from upmovies.link.retrieval.select import CandidateSet, ScoredCandidate
from upmovies.link.rule_scoring import ADMIN_UNLINK_NOTE
from upmovies.llm import Prompt
from upmovies.llm.types import CallResult, Usage
from upmovies.news.models import Story

_PROD_COMPOSE = Path(__file__).parents[3] / "docker-compose.prod.yml"


# --- The hold-out guard ------------------------------------------------------------------


def test_a_training_window_is_allowed():
    check_window(date(2026, 11, 30), date(2026, 12, 1), hold_out=False)


def test_a_window_ending_at_the_hold_out_is_allowed():
    check_window(date(2026, 11, 9), date(2026, 12, 7), hold_out=False)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 12, 7), date(2026, 12, 8)),
        (date(2026, 12, 6), date(2026, 12, 8)),  # starts before it, reaches into it
        (date(2026, 12, 20), date(2026, 12, 21)),
    ],
)
def test_a_window_reaching_the_hold_out_is_refused(start, end):
    with pytest.raises(HoldOutRefused, match="hold-out guard"):
        check_window(start, end, hold_out=False)


def test_a_hold_out_from_is_refused_as_such_whatever_to_says():
    # The DoD's literal command: `--from 2026-12-07` with the training day's `--to` left on.
    with pytest.raises(HoldOutRefused, match="hold-out guard"):
        check_window(date(2026, 12, 7), date(2026, 12, 1), hold_out=False)


def test_hold_out_flag_allows_the_hold_out():
    check_window(date(2026, 12, 7), date(2026, 12, 8), hold_out=True)


def test_an_empty_window_is_refused_even_with_the_flag():
    with pytest.raises(ValueError, match="empty window"):
        check_window(date(2026, 12, 1), date(2026, 12, 1), hold_out=True)


def test_to_defaults_to_one_day():
    args = parse_args(["--arrangement", "today", "--from", "2026-12-07"])
    assert args.end == date(2026, 12, 8)
    assert window_days(args.start, args.end) == [date(2026, 12, 7)]
    assert args.out == Path("replays/today_2026-12-07_2026-12-08")


# --- `today` is production's values ------------------------------------------------------


@cache
def _prod_compose() -> str:
    return _PROD_COMPOSE.read_text()


def _prod_fallback(name: str) -> str | None:
    """The compose seed `docker-compose.prod.yml` passes for `name`, or None if it passes none."""
    found = set(re.findall(rf'^ +{name}: "\$\{{{name}:-([^}}]*)\}}"', _prod_compose(), re.M))
    assert len(found) <= 1, f"{name} has two fallbacks: {found}"
    return found.pop() if found else None


def _production(name: str) -> str:
    """What production runs `name` at: its compose seed, else the code default."""
    fallback = _prod_fallback(name)
    if fallback is not None:
        return fallback
    by_alias = {f.alias: f for f in Settings.model_fields.values()}
    return str(by_alias[name].default)


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("LINK_PROVIDER", TODAY.link_provider),
        ("LINK_MODEL", TODAY.link_model),
        ("CLUSTER_PROVIDER", TODAY.cluster_provider),
        ("CLUSTER_MODEL", TODAY.cluster_model),
        ("LINK_BATCH_SIZE", TODAY.batch_size),
        ("LINK_CONFIDENCE_FLOOR", TODAY.floor),
        ("LINK_RETRIEVAL_THRESHOLD", TODAY.threshold),
        ("LINK_RETRIEVAL_MAX_CANDIDATES", TODAY.limit),
        ("LINK_CLUSTER_ATTACH_LIMIT", TODAY.attach_limit),
        ("LINK_CLUSTER_MAX_TOKENS", TODAY.cluster_max_tokens),
        ("LINK_SINGULAR_DEDUP_DAYS", TODAY.dedup_days),
        ("LINK_RELEASE_CHANGE_WINDOW_DAYS", TODAY.release_change_window_days),
        ("SWEEP_STORY_CONFIRM_DAYS", TODAY.story_confirm_days),
        ("LINK_RECENCY_DAYS", TODAY.recency_days),
    ],
)
def test_today_is_productions_value(setting, value):
    assert str(value) == _production(setting)


# --- What production stored ----------------------------------------------------------------

FILM_A, FILM_B = uuid4(), uuid4()


def _stored(
    status: str,
    film: UUID | None = None,
    note: str | None = None,
    *,
    linked_at: datetime | None = None,
    fetched_at: datetime = datetime(2026, 11, 30, 8, tzinfo=UTC),
) -> StoredVerdict:
    return StoredVerdict(
        story_id=uuid4(),
        url=f"https://example.com/{uuid4()}",
        fetched_at=fetched_at,
        published_at=None,
        link_status=status,
        film_id=film,
        link_note=note,
        link_confidence=0.9 if film else None,
        linked_at=linked_at,
    )


def test_run_starts_take_the_earliest_link_of_each_day_and_skip_admin_unlinks():
    early = datetime(2026, 11, 30, 9, 2, tzinfo=UTC)
    rows = [
        _stored("linked", FILM_A, linked_at=datetime(2026, 11, 30, 9, 40, tzinfo=UTC)),
        _stored("rejected", note="no-match", linked_at=early),
        _stored(
            "rejected", note=ADMIN_UNLINK_NOTE, linked_at=datetime(2026, 11, 30, 3, tzinfo=UTC)
        ),
    ]
    assert run_starts(rows) == {date(2026, 11, 30): early}


def test_rule_reject_days_are_the_days_production_rejected_by_rule():
    rows = [
        _stored(
            "rejected",
            note="rule-reject:no-title-token",
            # Fetched the evening before: the day is the run's, not the fetch's.
            fetched_at=datetime(2026, 11, 29, 22, tzinfo=UTC),
            linked_at=datetime(2026, 11, 30, 9, tzinfo=UTC),
        ),
        _stored("rejected", note="no-match", fetched_at=datetime(2026, 12, 1, 8, tzinfo=UTC)),
    ]
    assert rule_reject_days(rows) == {date(2026, 11, 30)}


def test_compare_verdicts_counts_matches_and_each_disagreement():
    same = _stored("linked", FILM_A)
    other = _stored("linked", FILM_A)
    both_reject = _stored("rejected", note="not-news:reaction")
    lost = _stored("linked", FILM_B)
    gained = _stored("rejected", note="mention")
    stale = _stored("rejected", note="stale-stage:casting")  # the cluster nulled the film
    zero = _stored("rejected", note="no-candidates")  # no model verdict
    undecided = _stored("linked", FILM_A)  # the replay's batch failed
    replayed = {
        same.story_id: FILM_A,
        other.story_id: FILM_B,
        both_reject.story_id: None,
        lost.story_id: None,
        gained.story_id: FILM_A,
        stale.story_id: FILM_A,
        zero.story_id: None,
    }
    check = compare_verdicts(
        [same, other, both_reject, lost, gained, stale, zero, undecided], replayed
    )
    assert check.compared == 5
    assert check.matched == 2
    assert check.outcomes == {
        "same film": 1,
        "different films": 1,
        "both reject": 1,
        "production links, replay rejects": 1,
        "production rejects, replay links": 1,
    }
    assert check.not_compared == {
        "production: stale-stage:*": 1,
        "production: no-candidates": 1,
        "replay: undecided": 1,
    }


def test_a_story_replays_on_the_day_production_linked_it_clamped_into_the_window():
    first, last = date(2026, 11, 30), date(2026, 12, 6)
    evening = _stored(
        "linked",
        FILM_A,
        fetched_at=datetime(2026, 11, 30, 22, tzinfo=UTC),
        linked_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    never_judged = _stored("pending", fetched_at=datetime(2026, 12, 2, 8, tzinfo=UTC))
    unlinked = _stored(
        "rejected",
        note=ADMIN_UNLINK_NOTE,
        fetched_at=datetime(2026, 12, 3, 8, tzinfo=UTC),
        linked_at=datetime(2026, 12, 5, 15, tzinfo=UTC),
    )
    after_window = _stored(
        "linked",
        FILM_A,
        fetched_at=datetime(2026, 12, 6, 23, tzinfo=UTC),
        linked_at=datetime(2026, 12, 7, 9, tzinfo=UTC),
    )
    assert replay_days([evening, never_judged, unlinked, after_window], first, last) == {
        evening.story_id: date(2026, 12, 1),
        never_judged.story_id: date(2026, 12, 2),
        unlinked.story_id: date(2026, 12, 3),
        after_window.story_id: last,
    }


# --- Pre-model steps, prompts and caches (NEU-3037) -------------------------------------


def _set(*titles: str) -> CandidateSet:
    films = [IndexedFilm(film_id=uuid4(), title=t, original_title=None, titles=()) for t in titles]
    return CandidateSet(
        scored=tuple(ScoredCandidate(film=f, score=1.0 - i / 10) for i, f in enumerate(films)),
        limit=len(films),
    )


def _arrangement(**changes) -> Arrangement:
    return dataclasses.replace(TODAY, name="test", **changes)


def test_today_runs_no_pre_model_step_beyond_the_rule():
    assert TODAY.split == "today"
    assert TODAY.candidate_set == "retrieved"
    assert not TODAY.reject_no_span and TODAY.news_cutoff is None
    assert not TODAY.untracked_hint and TODAY.gate_model is None
    assert not TODAY.needs_spans


def test_a_span_pruned_set_keeps_the_named_films_in_retrieval_order():
    cands = _set("A", "B", "C")
    a, _, c = cands.film_ids
    inputs = StepInputs(spans={"u": {"matched_film_ids": [str(c), str(a)]}})
    pruned = offered_set(_arrangement(candidate_set="span"), "u", cands, inputs)
    assert pruned.film_ids == (a, c)


def test_a_ranked_set_keeps_the_top_k_in_ranker_order():
    cands = _set("A", "B", "C")
    a, b, c = cands.film_ids
    inputs = StepInputs(ranks={"u": [str(c), str(a), str(b)]})
    ranked = offered_set(_arrangement(candidate_set="ranker", ranker_k=2), "u", cands, inputs)
    assert ranked.film_ids == (c, a)


def test_rejecters_fire_in_order_and_a_kept_story_goes_to_the_model():
    arrangement = _arrangement(candidate_set="span", reject_no_span=True, news_cutoff=0.5)
    empty = CandidateSet(scored=(), limit=0)
    inputs = StepInputs(
        spans={"u": {"spans": [], "matched_film_ids": []}, "v": {"spans": ["X"]}},
        news={"u": 0.9, "v": 0.1, "w": 0.9},
    )
    assert pre_model_rejection(arrangement, "u", empty, inputs) == "prune-empty"
    kept = _set("A")
    assert pre_model_rejection(arrangement, "u", kept, inputs) == "no-span"
    assert pre_model_rejection(arrangement, "v", kept, inputs) == "news-classifier"
    inputs_w = StepInputs(spans={"w": {"spans": ["A"]}}, news={"w": 0.9})
    assert pre_model_rejection(arrangement, "w", kept, inputs_w) is None


def test_an_arrangement_needing_a_file_it_was_not_given_is_refused():
    with pytest.raises(SystemExit, match="--spans"):
        load_step_inputs(_arrangement(reject_no_span=True), spans=None, news=None, ranks=None)


def test_the_identity_prompt_drops_news_value_and_keeps_the_traps():
    assert "announces or confirms something NEW" not in IDENTITY_LINK_INSTRUCTIONS
    assert "WHATEVER its news value" in IDENTITY_LINK_INSTRUCTIONS
    assert "franchise-generic casting/announcement traps" in IDENTITY_LINK_INSTRUCTIONS
    assert IDENTITY_LINK_INSTRUCTIONS.count('- "not-news":') == 0


def test_the_cluster_news_prompt_is_production_s_plus_the_news_paragraph():
    assert CLUSTER_NEWS_INSTRUCTIONS.startswith(_CLUSTER_INSTRUCTIONS)
    assert "NEWS VALUE." in CLUSTER_NEWS_INSTRUCTIONS[len(_CLUSTER_INSTRUCTIONS) :]


def test_the_gate_reads_each_listed_story_and_only_an_explicit_false_rejects():
    raw = (
        '[{"id": "a", "production_news": false}, {"id": "b", "production_news": true}, {"id": "c"}]'
    )
    assert parse_gate(raw) == {"a": False, "b": True, "c": True}


def test_the_gate_cache_key_covers_the_provider_and_what_the_story_shows():
    story = Story(id=uuid4(), url="u", title="t")
    haiku = _arrangement(gate_provider="anthropic", gate_model="m")
    key = gate_verdict_key(haiku, date(2026, 12, 1), story)
    assert key != gate_verdict_key(
        dataclasses.replace(haiku, gate_provider="deepinfra"), date(2026, 12, 1), story
    )
    assert key != gate_verdict_key(
        haiku, date(2026, 12, 1), Story(id=story.id, url="u", title="t2")
    )


def test_a_hold_out_run_never_reuses_a_cached_reply():
    on = parse_args(["--arrangement", "today", "--from", "2026-12-07", "--hold-out"])
    assert replay_cache(on) is None
    off = parse_args(["--arrangement", "today", "--from", "2026-11-30"])
    assert replay_cache(off) == Path("replays/cache")


def test_a_cached_link_decision_replays_against_its_candidate_set():
    cands = _set("A", "B")
    entry = StoryCandidates(story=Story(id=uuid4(), url="u", title="t"), candidates=cands)
    raw = json.dumps([{"id": str(entry.story.id), "film": 2, "confidence": 0.9, "reason": "about"}])
    decisions = decisions_by_story(raw, [entry])
    assert decisions[entry.story.id]["film"] == str(cands.film_ids[1])
    replayed = json.loads(replayed_reply(decisions, [entry]))
    assert replayed == [
        {"id": str(entry.story.id), "film": 2, "confidence": 0.9, "reason": "about"}
    ]


def test_the_call_cache_returns_a_stored_reply_and_skips_a_failed_one(tmp_path):
    cache = CallCache(tmp_path / "c.jsonl")
    prompt = Prompt(stable_prefix="p", user="u", max_tokens=10)
    key = cache.key("anthropic", "m", prompt)
    cache.put(key, CallResult(text="x", ok=False))
    assert cache.get(key) is None
    cache.put(key, CallResult(text="reply", usage=Usage(input_tokens=3, output_tokens=1)))
    again = CallCache(tmp_path / "c.jsonl").get(key)
    assert again is not None and again.text == "reply" and again.usage.input_tokens == 3


def test_each_arrangement_replays_on_its_own_scratch_database():
    source = make_url("postgresql+asyncpg://u@h/upmovies")
    assert scratch_url(source, "gate>link-haiku").database == "upmovies_replay_gate_link_haiku"
    assert scratch_url(source, "today").database != scratch_url(source, "span").database


def test_a_tally_with_pre_model_rejections_writes_as_json():
    tally = Tally()
    tally.pre_model_rejected["news-classifier"] += 2
    assert json.loads(json.dumps(tally.as_json()))["pre_model_rejected"] == {"news-classifier": 2}


# --- Credits rewound to the day's cut (NEU-3039, spec D-3039.1) -----------------------------

_FILM = uuid4()
_CUT = datetime(2026, 11, 20, 6, tzinfo=UTC)


def _cast(person: int, name: str, order: int, character: str | None = "Role") -> Credit:
    return Credit(_FILM, person, name, "cast", None, character, order)


def _change(person: int, name: str, change: str, at: datetime, kind="cast", job=None):
    return CreditChange(_FILM, person, name, kind, job, change, at)


def test_a_credit_added_after_the_cut_is_absent_at_it():
    """A casting story names an actor TMDB adds days later: the replay must not show it."""
    today = [_cast(1, "Lead", 0), _cast(2, "Newcomer", 1)]
    changes = [_change(2, "Newcomer", "added", datetime(2026, 11, 22, tzinfo=UTC))]
    assert [c.name for c in credits_at(today, changes, _CUT)] == ["Lead"]


def test_a_credit_removed_after_the_cut_returns_with_no_character_and_no_billing():
    today = [_cast(1, "Lead", 0)]
    changes = [_change(3, "Dropped", "removed", datetime(2026, 11, 25, tzinfo=UTC))]
    then = credits_at(today, changes, _CUT)
    assert [(c.name, c.character, c.order) for c in then] == [
        ("Lead", "Role", 0),
        ("Dropped", None, None),
    ]


def test_the_state_at_the_cut_is_the_one_before_the_first_later_change():
    """Added before the cut, removed after it, added again: present at the cut."""
    today = [_cast(2, "Back", 4)]
    changes = [
        _change(2, "Back", "added", datetime(2026, 11, 1, tzinfo=UTC)),
        _change(2, "Back", "removed", datetime(2026, 11, 21, tzinfo=UTC)),
        _change(2, "Back", "added", datetime(2026, 11, 23, tzinfo=UTC)),
    ]
    assert [c.name for c in credits_at(today, changes, _CUT)] == ["Back"]
    gone = [_change(5, "Gone", "added", datetime(2026, 11, 21, tzinfo=UTC))]
    gone.append(_change(5, "Gone", "removed", datetime(2026, 11, 24, tzinfo=UTC)))
    assert credits_at([], gone, _CUT) == []


def test_a_change_before_the_cut_leaves_todays_credit_as_it_is():
    today = [_cast(1, "Lead", 0)]
    changes = [_change(1, "Lead", "added", datetime(2026, 11, 2, tzinfo=UTC))]
    assert credits_at(today, changes, _CUT) == today


def test_a_crew_credit_is_keyed_on_its_job():
    director = Credit(_FILM, 7, "Auteur", "crew", "Director", None, None)
    changes = [_change(7, "Auteur", "added", datetime(2026, 11, 22, tzinfo=UTC), "crew", "Writer")]
    assert credits_at([director], changes, _CUT) == [director]


def test_the_rewound_index_shows_the_credits_of_the_cut_and_names_the_films_it_changed():
    other = indexed_film(film_id=uuid4(), title="Other", cast=["X"])
    film = indexed_film(
        film_id=_FILM, title="Casting Story", director="Auteur", cast=["Lead", "Newcomer"]
    )
    history = CreditHistory(
        credits={
            _FILM: [
                Credit(_FILM, 7, "Auteur", "crew", "Director", None, None),
                _cast(1, "Lead", 0),
                _cast(2, "Newcomer", 1),
            ]
        },
        changes={_FILM: [_change(2, "Newcomer", "added", datetime(2026, 11, 22, tzinfo=UTC))]},
    )
    index = build_index([other, film])
    rewound, changed = with_credits_rewound(index, history, _CUT)
    assert changed == {_FILM}
    then = rewound.film(_FILM)
    assert then is not None and then.cast == ("Lead",) and then.director == "Auteur"
    assert rewound.film(other.film_id) == other
    later, none = with_credits_rewound(index, history, datetime(2026, 11, 23, tzinfo=UTC))
    assert later is index and none == frozenset()


def test_the_link_cache_key_changes_only_for_a_story_shown_a_rewound_candidate():
    cands = _set("A", "B")
    entry = StoryCandidates(story=Story(id=uuid4(), url="u", title="t"), candidates=cands)
    day = date(2026, 11, 20)
    plain = link_verdict_key(TODAY, "p", day, entry, None)
    assert link_verdict_key(TODAY, "p", day, entry, None, frozenset({uuid4()})) == plain
    assert link_verdict_key(TODAY, "p", day, entry, None, frozenset({cands.film_ids[0]})) != plain


def test_the_identity_decider_links_the_top_film_only_at_or_over_its_cut_off():
    cands = _set("A", "B")
    a, b = cands.film_ids
    arrangement = _arrangement(candidate_set="ranker", ranker_k=2, identity_cutoff=0.9)
    inputs = StepInputs(
        ranks={"u": [str(b), str(a)], "v": [str(a), str(b)]},
        rank_scores={"u": [0.95, 0.1], "v": [0.5, 0.4]},
    )
    assert identity_decision(arrangement, "u", cands, inputs) == (b, 0.95)
    assert identity_decision(arrangement, "v", cands, inputs) is None
    assert identity_decision(TODAY, "u", cands, inputs) is None


def test_the_decider_s_link_is_noted_and_recorded_as_no_model_s():
    story = Story(id=uuid4(), url="u", title="t")
    film = uuid4()
    link_by_ranker(story, film, 0.97123)
    assert (story.link_status, story.film_id, story.link_confidence) == ("linked", film, 0.9712)
    assert story.link_note == "pre-model:identity-decider" and story.link_decided_by == "rule"


def test_the_people_source_adds_its_films_after_the_retrieved_ones():
    cands = _set("A", "B")
    extra = indexed_film(film_id=uuid4(), title="Untitled Project")
    index = build_index([*(c.film for c in cands.candidates), extra])
    inputs = StepInputs(people={"u": [str(extra.film_id), str(cands.film_ids[0])]})
    arrangement = _arrangement(people_source=True)
    widened = with_people_films(arrangement, "u", cands, index, inputs)
    assert widened.film_ids == (*cands.film_ids, extra.film_id)
    assert with_people_films(TODAY, "u", cands, index, inputs) is cands
    empty = CandidateSet(scored=(), limit=0)
    assert with_people_films(arrangement, "u", empty, index, inputs) is empty
