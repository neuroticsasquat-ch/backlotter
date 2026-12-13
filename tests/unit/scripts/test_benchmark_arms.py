"""The validators and the cluster replay as benchmark arms (NEU-3012). No network: every
completer here is a fake."""

import csv
import importlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from scripts.validate_clustering import FilmCase, cluster_run
from scripts.validate_summaries import JUDGE_ATTEMPTS, summary_run
from upmovies.link.cluster import _INSTRUCTIONS
from upmovies.link.validation import ValidationItem
from upmovies.llm import CallLog, CallResult
from upmovies.llm.offline import Arm, CallRecorder
from upmovies.synthesize.summarizer import StoryInput
from upmovies.synthesize.summary_eval import SummaryCase

# The scorer imports the replay by its bare name, as `python scripts/x.py` resolves it, so both
# are loaded that way here, one module under one name. Through `importlib` because neither the
# linter nor the type checker has `scripts/` on its path.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
replay = importlib.import_module("replay_cluster_casting_rule")
scorer = importlib.import_module("score_cluster_casting_reroute")

_CLUSTER_ARM = Arm(stage="cluster", provider="anthropic", model="claude-sonnet-5-5", effort=None)
_SUMMARY_ARM = Arm(stage="summarize", provider="anthropic", model="claude-haiku-5-5", effort=None)


class _Replies:
    """Answers each call with the next reply in `texts`."""

    def __init__(self, *texts: str):
        self._texts = list(texts)
        self.calls = 0

    async def complete_call(self, *, model, prompt, calls):
        self.calls += 1
        return calls.record(CallResult(text=self._texts.pop(0)))


# --- validate_clustering -------------------------------------------------------------------


def _film() -> FilmCase:
    labeled = [
        ValidationItem(
            url=f"u{i}",
            source="s",
            title=f"t{i}",
            relation="about",
            expected_film_tmdb_id=7,
            event_group="g",
        )
        for i in (1, 2)
    ]
    return FilmCase(tmdb_id=7, title="Film", release_date=None, labeled=labeled)


async def test_validate_clustering_stamps_parse_ok_false_on_a_reply_it_cannot_parse():
    recorder = CallRecorder(_CLUSTER_ARM)
    result = await cluster_run(
        client=_Replies("not json at all"),
        model="m",
        films=[_film()],
        run_date=date(2026, 12, 12),
        max_tokens=4096,
        recorder=recorder,
    )
    assert result.unparseable == 1 and result.predicted_clusters == []
    [call] = recorder.results(1)
    assert call.parse_ok is False


async def test_validate_clustering_stamps_parse_ok_true_and_groups_the_stories():
    reply = json.dumps({"events": [{"existing": None, "event_type": "casting", "stories": [1, 2]}]})
    recorder = CallRecorder(_CLUSTER_ARM)
    result = await cluster_run(
        client=_Replies(reply),
        model="m",
        films=[_film()],
        run_date=date(2026, 12, 12),
        max_tokens=4096,
        recorder=recorder,
    )
    assert result.predicted_clusters == [{"u1", "u2"}]
    assert recorder.results(1)[0].parse_ok is True


# --- validate_summaries --------------------------------------------------------------------


def _case() -> SummaryCase:
    return SummaryCase(
        name="c",
        as_of_date=date(2026, 7, 1),
        event_type="trailer",
        film_title="Film",
        stories=[StoryInput(title="Trailer out", dek="It dropped today.", source="s")],
        criteria="any",
    )


_BLURB = json.dumps({"summary": "The trailer is out."})
_PASS = json.dumps({"pass": True, "reason": "fine"})


async def test_validate_summaries_keeps_judge_calls_out_of_the_arm_and_asks_again():
    """The judge is not the arm: its calls go in their own log. A judge reply that does not
    parse is asked again rather than scored as a fail (D-3012.4)."""
    recorder = CallRecorder(_SUMMARY_ARM)
    judge_calls = CallLog()
    judge = _Replies("I think it passes", _PASS)

    passed = await summary_run(
        client=_Replies(_BLURB),
        model="m",
        prompt_version="9",
        judge=judge,
        judge_model="j",
        cases=[_case()],
        judge_calls=judge_calls,
        recorder=recorder,
    )

    assert passed == 1
    assert recorder.summary(1).calls == 1 and recorder.summary(1).parse_ok == 1
    assert [r.parse_ok for r in judge_calls.results] == [False, True]


async def test_validate_summaries_exits_when_the_judge_never_parses():
    judge = _Replies(*["no verdict"] * JUDGE_ATTEMPTS)
    with pytest.raises(SystemExit):
        await summary_run(
            client=_Replies(_BLURB),
            model="m",
            prompt_version="9",
            judge=judge,
            judge_model="j",
            cases=[_case()],
            judge_calls=CallLog(),
        )
    assert judge.calls == JUDGE_ATTEMPTS


async def test_validate_summaries_fails_a_case_whose_summary_call_fails():
    class _Failing:
        async def complete_call(self, *, model, prompt, calls):
            calls.record(CallResult(ok=False, error_type="RefusalError"))
            raise RuntimeError("refused")

    recorder = CallRecorder(_SUMMARY_ARM)
    judge = _Replies()
    passed = await summary_run(
        client=_Failing(),
        model="m",
        prompt_version="9",
        judge=judge,
        judge_model="j",
        cases=[_case()],
        judge_calls=CallLog(),
        recorder=recorder,
    )
    assert passed == 0 and judge.calls == 0
    assert recorder.summary(1).failed == 1


# --- the replay and its scorer -------------------------------------------------------------


def test_the_replay_builds_only_the_wordings_asked_for():
    """`joining` shipped, so its candidate refuses to build; a run of `old` must not need it."""
    assert replay._build_wordings("joining", ["old"]) == {"old": _INSTRUCTIONS}
    with pytest.raises(SystemExit):
        replay._build_wordings("joining", ["new"])


def _decisions(tmp_path: Path) -> str:
    path = tmp_path / "decisions.csv"
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["set_name", "film", "run_day", "event", "later_signing"])
        w.writerow(["continuation", "F", "2026-11-01", "e1", "no"])
    return str(path)


def _payload(event: str) -> str:
    return json.dumps(
        {
            "set": "continuation",
            "film": "F",
            "run_day": "2026-11-01",
            "event": event,
            "was_existing": 1,
            "placed": [1],
            "payload": {"new_stories": [{}], "existing_events": []},
        }
    )


def test_labelled_only_drops_an_unlabelled_payload_where_the_default_exits(tmp_path, capsys):
    lines = [_payload("e1"), _payload("e-after-the-reading")]
    decisions = _decisions(tmp_path)
    with pytest.raises(SystemExit):
        replay._load_cases(lines, decisions)
    cases = replay._load_cases(lines, decisions, labelled_only=True)
    assert [c.event for c in cases] == ["e1"]
    assert "dropped 1 payload(s)" in capsys.readouterr().err


def test_a_failed_replay_call_reads_back_as_an_error_landing(tmp_path):
    [case] = replay._load_cases([_payload("e1")], _decisions(tmp_path))
    path = str(tmp_path / "replies.jsonl.gz")
    ok = CallResult(text=json.dumps({"events": [{"existing": 1, "stories": [1]}]}), parse_ok=True)
    results = {
        replay._reply_key(case, "old", 1): ok,
        replay._reply_key(case, "old", 2): CallResult(ok=False, error_type="APIError"),
    }
    replay._write_raw(path, _CLUSTER_ARM, results)

    replies = replay._read_raw(path)
    assert replay._land(case, replies[replay._reply_key(case, "old", 1)]).label == "attach #1"
    assert replay._land(case, replies[replay._reply_key(case, "old", 2)]).label == "error"


def _case_of(set_name: str, later_signing: str):
    return replay.Case(set_name, "F", "2026-11-01", "e", later_signing, 1, [1], {})


def test_the_scorer_counts_where_each_decision_ends():
    """D-3012.6: a later signing ends as a new casting event whether the check re-routed it or
    the model formed it; a continuation ends attached whether kept or stale-kept."""
    cases = [
        _case_of("over-merge", "yes"),
        _case_of("over-merge", "yes"),
        _case_of("over-merge", "yes"),
        _case_of("continuation", "no"),
        _case_of("continuation", "no"),
        _case_of("continuation", "no"),
        _case_of("over-merge", "no"),
    ]
    labels = [
        "rerouted",
        "model-new-casting",
        "kept",
        "kept",
        "stale-kept",
        "model-new-casting",
        "rerouted",
    ]
    got = {(i, 1): scorer.Verdict(label) for i, label in enumerate(labels)}
    assert scorer.end_outcomes(cases, got, 1) == ((2, 3), (2, 3))
