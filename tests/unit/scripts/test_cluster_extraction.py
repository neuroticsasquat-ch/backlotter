"""NEU-3056's cheaper-extraction tooling, with no model call (spec § *Tests*).

The two arms are prompt edits and a reply merge (`scripts/cluster_extraction_arms.py`); the
replay asks for them by arrangement and repeat (`scripts/replay_arrangement.py`); the scorer
reads the nine runs (`scripts/spike_score.py extraction`). The runs themselves call models and
are run by hand.
"""

import hashlib
import importlib
import io
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from scripts import cluster_extraction_arms as arms
from scripts.replay_arrangement import (
    ARRANGEMENTS,
    TODAY,
    CallCache,
    Replies,
    Run,
    StepInputs,
    Tally,
    _digest,
    _split_extraction,
    arrangement_block,
    cost_parts,
    link_verdict_key,
    parse_args,
)
from scripts.spike_score import (
    ExtractionRun,
    names_bar,
    names_floor,
    pair_scores,
    set_f1,
    ship_rule,
)
from upmovies.link.cluster import (
    _INSTRUCTIONS,
    CLUSTER_NEWS_INSTRUCTIONS,
    parse_cluster_groups,
    parse_cluster_mentions,
    parse_cluster_organisations,
)
from upmovies.llm import CallLog, CallResult, Prompt
from upmovies.llm.pricing import rates_for
from upmovies.llm.types import Usage

BASES = (_INSTRUCTIONS, CLUSTER_NEWS_INSTRUCTIONS)
ORG_TYPES = ("company_attached", "company_removed", "collection_attached", "collection_removed")

# --- The arms' prompts -------------------------------------------------------------------


@pytest.mark.parametrize("base", BASES, ids=["instructions", "cluster-news"])
def test_skip_adds_one_instruction_and_changes_nothing_else(base: str) -> None:
    control = arms.arm_instructions("control", base)
    edited = arms.arm_instructions("skip", base)
    assert edited.replace(arms.SKIP_INSTRUCTION, "", 1) == control
    assert edited.count(arms.SKIP_INSTRUCTION) == 1


@pytest.mark.parametrize("base", BASES, ids=["instructions", "cluster-news"])
def test_production_is_the_skip_arm_word_for_word(base: str) -> None:
    """NEU-3058 shipped `skip`: production's prompt is that arm's text, sentence and place."""
    assert arms.arm_instructions("skip", base) == base
    assert "at all." + arms.SKIP_INSTRUCTION in base


@pytest.mark.parametrize(
    ("base", "digest"),
    [(_INSTRUCTIONS, "db12fabb6c9f7c35"), (CLUSTER_NEWS_INSTRUCTIONS, "6422b1ea9afed28d")],
    ids=["instructions", "cluster-news"],
)
def test_control_is_still_the_prompt_the_spike_replayed(base: str, digest: str) -> None:
    """Without the shipped skip, each prompt is the hold-out's again (D-3047.10), so the
    spike's control arm and its cached replies still stand."""
    control = arms.arm_instructions("control", base)
    assert hashlib.sha256(control.encode()).hexdigest()[:16] == digest


def test_control_refuses_a_prompt_without_the_shipped_skip() -> None:
    with pytest.raises(arms.ArmEditError):
        arms.control_instructions(arms.control_instructions(_INSTRUCTIONS))


@pytest.mark.parametrize("base", BASES, ids=["instructions", "cluster-news"])
def test_split_grouping_prompt_names_neither_output_key(base: str) -> None:
    edited = arms.arm_instructions("split", base)
    assert '"mentions"' not in edited
    assert '"organisations"' not in edited
    assert "evidence_span" not in edited
    for org_type in ORG_TYPES:
        assert f'- "{org_type}":' in edited
    # What is left is a cut of the base: the groups' contract and shape stand.
    assert '"stories": [<story number n>, ...]}]}' in edited
    assert edited.startswith(base[:200])
    if base is CLUSTER_NEWS_INSTRUCTIONS:
        assert edited.endswith(CLUSTER_NEWS_INSTRUCTIONS[len(_INSTRUCTIONS) :])


def test_split_extraction_prompt_holds_both_contracts_word_for_word() -> None:
    prompt = arms.split_extraction_instructions()
    person = _INSTRUCTIONS[
        _INSTRUCTIONS.index('Separately from the events, list in "mentions"') : _INSTRUCTIONS.index(
            "Return ONLY JSON"
        )
    ].strip()
    org = _INSTRUCTIONS[
        _INSTRUCTIONS.index('Separately again, list in "organisations"') : _INSTRUCTIONS.index(
            "So the JSON object returned has three"
        )
    ].strip()
    assert person in prompt
    assert org in prompt
    assert "three top-level keys" not in prompt
    assert "Every event must be a beat in THIS film's own life." in prompt
    assert 'A "release_date" event requires a story announcing a NEW' in prompt
    for org_type in ORG_TYPES:
        assert f'- "{org_type}":' in prompt
    assert '- "trailer" means a promotional VIDEO' in prompt
    assert "collection_removed, other, off_topic" in prompt


@pytest.mark.parametrize("arm", ["skip", "split"])
def test_an_edit_whose_anchor_is_gone_or_doubled_fails_loudly(arm: arms.ClusterArm) -> None:
    # Each arm's last anchor: the organisation contract's end for `skip`, its start for `split`.
    anchor = "Return [] for it" if arm == "skip" else "Separately again"
    gone = _INSTRUCTIONS.replace(anchor, "Also")
    doubled = _INSTRUCTIONS + "\n\n" + _INSTRUCTIONS[_INSTRUCTIONS.index(anchor) :]
    edit = arms.skip_instructions if arm == "skip" else arms.split_grouping_instructions
    for broken in (gone, doubled):
        with pytest.raises(arms.ArmEditError):
            edit(broken)


SPLIT_ANCHORS = (
    'Separately from the events, list in "mentions"',
    "Return ONLY JSON — no prose, no markdown:",
    ', "mentions": [{"n": <story number n>',
    '"joining": true | false | null, "evidence_span": <short quote>}]',
    ' "mentions" is independent of the grouping',
    'Separately again, list in "organisations"',
    "Return [] for it when the new stories name no studio or franchise at all.",
)


@pytest.mark.parametrize("anchor", SPLIT_ANCHORS)
def test_every_split_anchor_is_required_once(anchor: str) -> None:
    assert _INSTRUCTIONS.count(anchor) == 1
    with pytest.raises(arms.ArmEditError):
        arms.split_grouping_instructions(_INSTRUCTIONS.replace(anchor, "XX"))


def test_an_arm_edits_only_a_production_prompt() -> None:
    with pytest.raises(arms.ArmEditError):
        arms.arm_instructions("skip", "some other prompt")
    assert arms.arm_instructions("control", _INSTRUCTIONS) == arms.control_instructions(
        _INSTRUCTIONS
    )


# --- The merged reply ------------------------------------------------------------------------


def _user(n: int) -> str:
    return json.dumps(
        {
            "as_of_date": "2026-12-01",
            "film": {"title": "F", "year": 2027, "release_date": None},
            "existing_events": [{"event": 1, "type": "casting", "confidence": "confirmed"}],
            "new_stories": [
                {"n": i, "title": f"t{i}", "summary": f"s{i}"} for i in range(1, n + 1)
            ],
        }
    )


GROUPING = json.dumps(
    {
        "events": [
            {"existing": 1, "type": None, "confidence": None, "stories": [1]},
            {"existing": None, "type": "off_topic", "confidence": None, "stories": [2]},
            {"existing": None, "type": "casting", "confidence": "confirmed", "stories": [3]},
        ]
    }
)
EXTRACTION = json.dumps(
    {
        "mentions": [
            {
                "n": 3,
                "name_as_written": "Ann Lee",
                "role": "Rose",
                "department": "Acting",
                "title_mentioned": None,
                "event_type": "casting",
                "joining": True,
                "evidence_span": "Ann Lee joins",
            }
        ],
        "organisations": [
            {
                "n": 1,
                "name_as_written": "A24",
                "kind": "company",
                "title_mentioned": None,
                "event_type": "company_attached",
                "evidence_span": "A24 boards",
            }
        ],
    }
)


def test_an_attach_group_is_kept_and_an_off_topic_one_dropped() -> None:
    groups = parse_cluster_groups(GROUPING, n_stories=3)
    assert groups is not None
    assert arms.kept_numbers(groups) == [1, 3]
    assert arms.dropped_numbers(groups) == {2}


def test_the_first_group_naming_a_story_claims_it() -> None:
    raw = json.dumps(
        {
            "events": [
                {"existing": None, "type": "off_topic", "confidence": None, "stories": [1]},
                {"existing": 1, "type": None, "confidence": None, "stories": [1, 2]},
            ]
        }
    )
    assert arms.grouping_kept(raw, 2) == [2]


def test_the_second_call_sees_only_kept_stories_under_their_number() -> None:
    prompt = arms.extraction_prompt(_user(3), [1, 3], 8192)
    payload = json.loads(prompt.user)
    assert [s["n"] for s in payload["new_stories"]] == [1, 3]
    assert payload["new_stories"][1] == {"n": 3, "title": "t3", "summary": "s3"}
    # The rest of the payload is the grouping call's: the existing events, not the groups.
    assert {k: v for k, v in payload.items() if k != "new_stories"} == {
        k: v for k, v in json.loads(_user(3)).items() if k != "new_stories"
    }
    assert prompt.stable_prefix == arms.split_extraction_instructions()


def test_the_merged_text_goes_through_production_parsers() -> None:
    merged = arms.merged_reply(GROUPING, arms.parse_extraction(EXTRACTION))
    groups = parse_cluster_groups(merged, n_stories=3)
    assert groups is not None and len(groups) == 3
    [mention] = parse_cluster_mentions(merged, n_stories=3)
    assert (mention.story_index, mention.name_as_written, mention.joining) == (3, "Ann Lee", True)
    [org] = parse_cluster_organisations(merged, n_stories=3)
    assert (org.story_index, org.kind, org.event_type) == (1, "company", "company_attached")


def test_no_extraction_merges_empty_lists() -> None:
    merged = json.loads(arms.merged_reply(GROUPING, None))
    assert merged["mentions"] == [] and merged["organisations"] == []


def test_an_unparseable_second_reply_raises() -> None:
    for raw in ("not json", "[1, 2]"):
        with pytest.raises(arms.ExtractionParseError):
            arms.parse_extraction(raw)


class _Gateway:
    """Answers each call with the next reply, recording the prompts."""

    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.prompts: list[tuple[str, Prompt]] = []

    def for_stage(self, stage: str) -> "_Gateway":
        assert stage == "cluster"
        return self

    async def complete_call(self, *, model: str, prompt: Prompt, calls: CallLog) -> CallResult:
        self.prompts.append((model, prompt))
        return calls.record(CallResult(text=self.replies.pop(0), thinking_tokens=7))


def _run(gateway: _Gateway) -> Run:
    arrangement = ARRANGEMENTS["identity>cluster-news-split"]
    return Run(
        gateway=gateway,  # type: ignore[arg-type]
        arrangement=arrangement,
        replies=Replies(io.StringIO(), {}),
        inputs=StepInputs(),
    )


async def test_split_asks_haiku_for_the_kept_stories() -> None:
    gateway = _Gateway(EXTRACTION)
    run = _run(gateway)
    prompt = Prompt(stable_prefix="x", user=_user(3), max_tokens=8192)
    calls = CallLog()
    merged, asked = await _split_extraction(run, calls, prompt, CallResult(text=GROUPING), 3)
    [(model, sent)] = gateway.prompts
    assert model == "claude-haiku-5-5"
    assert [s["n"] for s in json.loads(sent.user)["new_stories"]] == [1, 3]
    assert asked is not None and asked[0].thinking_tokens == 7
    assert calls.results[-1].parse_ok is True
    assert len(parse_cluster_mentions(merged, n_stories=3)) == 1


async def test_split_makes_no_second_call_with_no_kept_story() -> None:
    gateway = _Gateway()
    run = _run(gateway)
    dropped = json.dumps(
        {"events": [{"existing": None, "type": "off_topic", "confidence": None, "stories": [1]}]}
    )
    prompt = Prompt(stable_prefix="x", user=_user(1), max_tokens=8192)
    merged, asked = await _split_extraction(run, CallLog(), prompt, CallResult(text=dropped), 1)
    assert asked is None and gateway.prompts == []
    assert run.tally.extract_skipped_no_kept == 1
    assert json.loads(merged)["mentions"] == []


async def test_an_unparseable_second_reply_fails_the_film() -> None:
    """`_cluster_film` applies nothing when this raises, so the film's stories stay
    unclustered, as a cluster parse failure leaves them."""
    gateway = _Gateway("I could not do that")
    run = _run(gateway)
    prompt = Prompt(stable_prefix="x", user=_user(3), max_tokens=8192)
    calls = CallLog()
    with pytest.raises(arms.ExtractionParseError):
        await _split_extraction(run, calls, prompt, CallResult(text=GROUPING), 3)
    assert calls.results[-1].parse_ok is False
    assert run.tally.extract_parse_failed == 1


async def test_an_unparseable_grouping_reply_makes_no_second_call() -> None:
    gateway = _Gateway()
    run = _run(gateway)
    prompt = Prompt(stable_prefix="x", user=_user(3), max_tokens=8192)
    merged, asked = await _split_extraction(run, CallLog(), prompt, CallResult(text="nope"), 3)
    assert (merged, asked, gateway.prompts) == ("nope", None, [])


# --- The casting test's arm (D-3056.8) -------------------------------------------------------

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
casting = importlib.import_module("replay_cluster_casting_rule")


async def test_the_casting_replay_merges_splits_second_reply() -> None:
    gateway = _Gateway(EXTRACTION)
    payload = json.loads(_user(3))
    result, extract = await casting.split_reply(
        gateway,
        grouping=CallResult(text=GROUPING, parse_ok=True),
        payload=payload,
        extract_model="claude-haiku-5-5",
        max_tokens=8192,
    )
    assert extract is not None and extract.parse_ok is True
    assert len(parse_cluster_mentions(result.text, n_stories=3)) == 1


async def test_the_casting_replay_reads_a_failed_second_reply_as_unparsed() -> None:
    gateway = _Gateway("nope")
    result, _ = await casting.split_reply(
        gateway,
        grouping=CallResult(text=GROUPING, parse_ok=True),
        payload=json.loads(_user(3)),
        extract_model="claude-haiku-5-5",
        max_tokens=8192,
    )
    assert result.parse_ok is False
    assert parse_cluster_groups(result.text, n_stories=3) is None


def test_the_casting_replay_builds_the_arms_wording() -> None:
    built = casting._build_wordings("joining", ["new"], "split")
    assert built == {"new": arms.arm_instructions("split", _INSTRUCTIONS)}


# --- Repeats, the cache and the thinking count -------------------------------------------


def test_without_a_rep_the_cluster_cache_key_is_unchanged(tmp_path: Path) -> None:
    cache = CallCache(tmp_path / "cluster.jsonl")
    prompt = Prompt(stable_prefix="p", user="u", max_tokens=8192)
    before = _digest("anthropic", "claude-opus-5-5", "p", "u", 8192)
    assert cache.key("anthropic", "claude-opus-5-5", prompt) == before
    one = cache.key("anthropic", "claude-opus-5-5", prompt, 1)
    two = cache.key("anthropic", "claude-opus-5-5", prompt, 2)
    assert len({before, one, two}) == 3


def test_rep_reaches_no_other_key_and_names_the_out_dir() -> None:
    argv = ["--arrangement", "identity>cluster-news-skip", "--from", "2026-11-30"]
    assert parse_args([*argv, "--rep", "2"]).out.name.endswith("_rep2")
    assert parse_args(argv).rep is None
    assert parse_args(argv).out.name == "identity>cluster-news-skip_2026-11-30_2026-12-01"
    # The link verdict key takes no rep: every repeat reads the same verdicts.
    with pytest.raises(TypeError):
        link_verdict_key(TODAY, "p", date(2026, 12, 1), None, None, rep=1)  # type: ignore[call-arg]


def test_a_cached_reply_without_thinking_reads_as_unknown(tmp_path: Path) -> None:
    path = tmp_path / "cluster.jsonl"
    usage = {"input_tokens": 1, "output_tokens": 2}
    path.write_text(json.dumps({"key": "old", "text": "{}", "usage": usage}) + "\n")
    cache = CallCache(path)
    hit = cache.get("old")
    assert hit is not None and hit.thinking_tokens is None
    cache.put("new", CallResult(text="{}", thinking_tokens=0))
    again = CallCache(path).get("new")
    assert again is not None and again.thinking_tokens == 0


def test_cost_parts_split_thinking_from_the_visible_reply() -> None:
    rates = rates_for("anthropic", "claude-opus-5-5")
    merged = arms.merged_reply(GROUPING, arms.parse_extraction(EXTRACTION))
    result = CallResult(text=merged, usage=Usage(input_tokens=1000, output_tokens=500))
    parts = cost_parts(replace(result, thinking_tokens=200), rates, n_stories=3)
    output = rates.output_per_mtok * 500 / 1e6
    assert parts["thinking"] == pytest.approx(output * 200 / 500)
    visible = sum(parts[p] for p in ("groups", "extraction_kept", "extraction_dropped"))
    assert visible == pytest.approx(output * 300 / 500)
    assert parts["extraction_dropped"] == 0.0  # the off_topic story named nobody
    unknown = cost_parts(result, rates, n_stories=3)
    assert unknown["thinking"] == 0.0
    assert unknown["output_thinking_unknown"] == pytest.approx(output)


def test_the_arms_are_the_shipped_arrangement_with_another_cluster_call() -> None:
    shipped = ARRANGEMENTS["identity>cluster-news"]
    skip, split = (
        ARRANGEMENTS["identity>cluster-news-skip"],
        ARRANGEMENTS["identity>cluster-news-split"],
    )
    assert replace(skip, name=shipped.name, cluster_arm="control") == shipped
    assert split.extract_model == "claude-haiku-5-5"
    # A block written before the arm fields existed still compares equal.
    assert "cluster_arm" not in arrangement_block(TODAY)
    assert arrangement_block(split)["cluster_arm"] == "split"


# --- The scores and the rules (D-3056.6, D-3056.7) -------------------------------------------


def _mention(url: str, name: str, **fields: Any) -> dict[str, Any]:
    return {"kind": "person", "url": url, "name_as_written": name, **fields}


def test_set_f1() -> None:
    assert set_f1(set(), set()) == 1.0
    assert set_f1({("a",)}, set()) == 0.0
    assert set_f1({("a",), ("b",)}, {("a",)}) == pytest.approx(2 / 3)


def test_the_four_scores_leave_out_a_story_only_one_run_clustered() -> None:
    a = ExtractionRun(
        "a",
        {"u1": "F", "u2": "F", "u3": "F"},
        [
            _mention("u1", "Ann Lee", event_type="casting", joining=True),
            _mention("u1", "Bo Diaz", event_type="casting", joining=False),
            _mention("u2", "Cy Fox"),
            _mention("u3", "Only In A"),
            {"kind": "company", "url": "u1", "name_as_written": "A24"},
        ],
    )
    b = ExtractionRun(
        "b",
        # u3 is not clustered by b, and u2 is clustered on another film: both are left out.
        {"u1": "F", "u2": "G"},
        [
            _mention("u1", "ann  lee", event_type="casting", joining=True),
            _mention("u1", "Bo Diaz", event_type="casting", joining=True),
            _mention("u2", "Cy Fox"),
            {"kind": "company", "url": "u1", "name_as_written": "A24"},
            {"kind": "collection", "url": "u1", "name_as_written": "A24"},
        ],
    )
    scores = pair_scores(a, b)
    assert scores["people"] == 1.0
    assert scores["casting"] == 1.0
    assert scores["joining"] == pytest.approx(2 / 3)
    assert scores["organisations"] == pytest.approx(2 / 3)


def test_the_floor_is_the_mean_over_controls_pairs() -> None:
    def run(name: str, people: list[str]) -> ExtractionRun:
        return ExtractionRun(name, {"u": "F"}, [_mention("u", p) for p in people])

    floor = names_floor([run("1", ["a", "b"]), run("2", ["a", "b"]), run("3", ["a"])])
    assert floor["people"] == pytest.approx((1.0 + 2 / 3 + 2 / 3) / 3)


FLOOR = {"people": 0.98, "organisations": 0.95, "casting": 0.95, "joining": 0.97}


@pytest.mark.parametrize(
    ("delta", "passes"), [(-0.05, True), (-0.0501, False), (0.0, True), (0.01, True)]
)
def test_the_names_bar_at_and_either_side_of_its_limit(delta: float, passes: bool) -> None:
    for name in FLOOR:
        scores = dict(FLOOR)
        scores[name] = FLOOR[name] + delta
        bar = names_bar(FLOOR, scores)
        assert bar["passes"] is passes
        assert bar["each"][name] is passes


CONTROL = {"found": 40.0, "f1": 0.6, "cost": 2.0}


@pytest.mark.parametrize(
    ("change", "test", "passes"),
    [
        ({"found": 39.0}, "found", True),
        ({"found": 38.9}, "found", False),
        ({"f1": 0.585}, "f1", True),
        ({"f1": 0.5849}, "f1", False),
        ({"cost": 1.8}, "cost", True),
        ({"cost": 1.8001}, "cost", False),
        ({"found": 41.0, "f1": 0.7, "cost": 0.5}, "cost", True),
    ],
)
def test_the_ship_rule_at_and_either_side_of_each_limit(
    change: dict[str, float], test: str, passes: bool
) -> None:
    arm = {"found": 40.0, "f1": 0.6, "cost": 1.0, **change}
    rule = ship_rule(CONTROL, arm)
    assert rule[test] is passes
    assert rule["passes"] is passes


def test_tally_carries_the_split_counts() -> None:
    assert {"extract_skipped_no_kept", "extract_parse_failed"} <= set(Tally().as_json())
