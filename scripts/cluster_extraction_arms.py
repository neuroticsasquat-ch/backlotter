"""The two cheaper-extraction arms of NEU-3056, as prompt edits and a reply merge (spec D-3056.1).

Pure: no database, no model call. `replay_arrangement.py` and `replay_cluster_casting_rule.py`
both read it, so an arm is the same text in the end-to-end replay and in the casting test.

- **`skip`**: production's cluster prompt with one added instruction, that a story put in an
  `off_topic` group contributes no mentions and no organisations.
- **`split`**: production's cluster prompt with the two extraction contracts and their output
  keys cut out, for Opus to group with; then a second prompt, for Haiku 5.5, holding those two
  contracts word for word, the event-type vocabulary with its definitions and the output shape,
  sent only the kept stories under their original `n`. The two replies are merged into one
  object of today's shape, which `apply_cluster_decisions` reads unchanged (D-3056.3).

Each edit is written once, as cuts and insertions anchored on production's text, and applied to
both `_INSTRUCTIONS` and `CLUSTER_NEWS_INSTRUCTIONS` (D-3056.4). An anchor that is not found
exactly once raises, so a production prompt edited since cannot be silently half-cut.

The prompts are frozen by the freeze commit (D-3056.4): changed after it only if a parse check
reply does not parse.

`skip` shipped (NEU-3058): production's prompts carry `SKIP_INSTRUCTION` since, so `control` is
production with that sentence taken out again, the spike's control word for word, and `skip` is
production. Every arm still starts from the text the spike replayed, so its cached replies hold.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from upmovies.link.cluster import (
    _INSTRUCTIONS,
    CLUSTER_NEWS_INSTRUCTIONS,
    ClusterGroup,
    _extract_json_object,
    parse_cluster_groups,
)
from upmovies.llm import Prompt

ClusterArm = Literal["control", "skip", "split"]
ARMS: tuple[ClusterArm, ...] = ("control", "skip", "split")


class ArmEditError(ValueError):
    """An arm's anchor is not in the production prompt exactly once."""


class ExtractionParseError(ValueError):
    """`split`'s second reply is not a JSON object: the film fails as a cluster parse failure
    does today (D-3056.3)."""


def _once(text: str, anchor: str, what: str) -> int:
    n = text.count(anchor)
    if n != 1:
        raise ArmEditError(f"expected one {what} in the cluster prompt, found {n}")
    return text.index(anchor)


def _cut(text: str, start: str, end: str, what: str, *, keep_end: bool) -> str:
    """`text` without the span from `start` up to `end`, `end` kept or cut with it."""
    i = _once(text, start, f"start of {what}")
    j = text.find(end, i)
    if j == -1 or text.count(end) != 1:
        raise ArmEditError(f"expected one end of {what} in the cluster prompt")
    stop = j if keep_end else j + len(end)
    return text[:i] + text[stop:]


def _span(text: str, start: str, end: str, what: str) -> str:
    """The span of `text` from `start` to the end of `end`, both included."""
    i = _once(text, start, f"start of {what}")
    j = text.find(end, i)
    if j == -1:
        raise ArmEditError(f"no end of {what} after its start in the cluster prompt")
    return text[i : j + len(end)]


# --- Anchors in production's `_INSTRUCTIONS` ---------------------------------------------

# The person contract: from its opening words to the blank line before the output shape.
_PERSON_START = 'Separately from the events, list in "mentions"'
_PERSON_END = "the person. Quote it, do not paraphrase."
_SHAPE_START = "Return ONLY JSON — no prose, no markdown:"
# The person half of the output shape, after the events array.
_SHAPE_MENTIONS_START = ', "mentions": [{"n": <story number n>'
_SHAPE_MENTIONS_END = '"joining": true | false | null, "evidence_span": <short quote>}]'
_INDEPENDENT = (
    ' "mentions" is independent of the grouping: a story with no person named contributes '
    "none, a story naming four people contributes four."
)
# The organisation contract: from its opening words to the end of `_INSTRUCTIONS`.
_ORG_START = 'Separately again, list in "organisations"'
_ORG_END = "Return [] for it when the new stories name no studio or franchise at all."
# The event-type vocabulary and its definitions.
_TYPE_LIST_START = '- "type": one of announced, casting,'
_TYPE_LIST_END = "collection_removed, other, off_topic"
_BEATS_START = '- "trailer" means a promotional VIDEO'
_BEATS_END = 'or "off_topic" if it reports no fact about this film at all).'
_ORG_TYPES_START = "The four ORGANISATION types in the"
_ORG_TYPES_END = 'and a release-date story stays "release_date".'
_OFF_TOPIC_START = "Every event must be a beat in THIS film's own life."
# The first "dropped rather than recorded." after its start ends the off_topic paragraph.
_OFF_TOPIC_END = '"confidence": null so it is dropped rather than recorded.'
_RELEASE_START = 'A "release_date" event requires a story announcing a NEW or CHANGED'
_RELEASE_END = "same as a plain restatement."
# The organisation contract without its closing output-shape lines, which name three top-level
# keys: the extraction prompt states its own shape.
_ORG_CONTRACT_END = "the organisation. Quote it, do not paraphrase."

# --- `skip` ------------------------------------------------------------------------------

SKIP_INSTRUCTION = (
    '\n\nOne exception to both "mentions" and "organisations": a story you put in a group with '
    '"type": "off_topic" is dropped, so it contributes no entry to either list. List the people '
    "and organisations of the stories in every other group only."
)


def skip_instructions(base: str) -> str:
    """`base` with `SKIP_INSTRUCTION` after the organisation contract's last line."""
    i = _once(base, _ORG_END, "end of the organisation contract") + len(_ORG_END)
    return base[:i] + SKIP_INSTRUCTION + base[i:]


def control_instructions(base: str) -> str:
    """A production prompt as it was before NEU-3058 shipped `skip`: without
    `SKIP_INSTRUCTION`, which must sit right after the organisation contract's last line."""
    i = _once(base, _ORG_END + SKIP_INSTRUCTION, "shipped skip instruction") + len(_ORG_END)
    return base[:i] + base[i + len(SKIP_INSTRUCTION) :]


# --- `split` -----------------------------------------------------------------------------


def split_grouping_instructions(base: str) -> str:
    """`base` without the person and organisation contracts and their output keys. The four
    organisation event types stay: they are group types."""
    text = _cut(base, _PERSON_START, _SHAPE_START, "the person contract", keep_end=True)
    text = _cut(
        text, _SHAPE_MENTIONS_START, _SHAPE_MENTIONS_END, "the mentions shape", keep_end=False
    )
    i = _once(text, _INDEPENDENT, "mentions-independence sentence")
    text = text[:i] + text[i + len(_INDEPENDENT) :]
    i = _once(text, "\n\n" + _ORG_START, "start of the organisation contract")
    j = _once(text, _ORG_END, "end of the organisation contract") + len(_ORG_END)
    return text[:i] + text[j:]


_EXTRACT_INTRO = """You extract the PEOPLE and ORGANISATIONS a single film's news stories name. \
You are given the FILM, its EXISTING recent events (numbered from 1) and NEW stories (each \
with an integer id "n"). Another step groups the new stories into events; you do not group \
them, and you return no events. Where the text below says to put a story in a group, that is \
the grouping step's instruction: it tells you what the event types mean.

Each entry you return names the beat of its story it is connected with, from the vocabulary of \
event types the grouping step uses, as it defines them:

"""

_EXTRACT_SHAPE = """

Return ONLY JSON — no prose, no markdown — an object with exactly these two top-level keys and \
no "events" key:
{"mentions": [{"n": <story number n>, "name_as_written": <name>, "role": <role or null>, \
"department": <department or null>, "title_mentioned": <other title or null>, \
"event_type": <type or null>, "joining": true | false | null, "evidence_span": <short quote>}], \
"organisations": [{"n": <story number n>, "name_as_written": <name>, \
"kind": "company" | "collection", "title_mentioned": <other title or null>, \
"event_type": <type or null>, "evidence_span": <short quote>}]}
A story naming no person contributes no "mentions" entry, and a story naming no studio or \
franchise no "organisations" entry. Return [] for a list with no entries."""


def split_extraction_instructions() -> str:
    """Haiku's prompt: the two contracts word for word, the event-type vocabulary with its
    definitions, and the output shape, all cut from `_INSTRUCTIONS`. The same for a
    cluster-news film: news value is the grouping call's question."""
    base = control_instructions(_INSTRUCTIONS)
    vocabulary = "\n\n".join(
        (
            _span(base, _TYPE_LIST_START, _TYPE_LIST_END, "the type list"),
            _span(base, _BEATS_START, _BEATS_END, "the beat definitions"),
            _span(base, _OFF_TOPIC_START, _OFF_TOPIC_END, "the off_topic definition"),
            _span(base, _RELEASE_START, _RELEASE_END, "the release_date definition"),
            _span(base, _ORG_TYPES_START, _ORG_TYPES_END, "the organisation types"),
        )
    )
    person = _span(base, _PERSON_START, _PERSON_END, "the person contract")
    org = _span(base, _ORG_START, _ORG_CONTRACT_END, "the organisation contract")
    return _EXTRACT_INTRO + vocabulary + "\n\n" + person + "\n\n" + org + _EXTRACT_SHAPE


def arm_instructions(arm: ClusterArm, base: str) -> str:
    """The grouping call's instructions under `arm`, for a base production prompt."""
    if base not in (_INSTRUCTIONS, CLUSTER_NEWS_INSTRUCTIONS):
        raise ArmEditError("an arm edits only _INSTRUCTIONS or CLUSTER_NEWS_INSTRUCTIONS")
    control = control_instructions(base)
    if arm == "control":
        return control
    if arm == "skip":
        return skip_instructions(control)
    return split_grouping_instructions(control)


def arm_prompt(arm: ClusterArm, prompt: Prompt) -> Prompt:
    """Production's cluster request with the arm's instructions in place of its own."""
    return Prompt(
        stable_prefix=arm_instructions(arm, prompt.stable_prefix),
        user=prompt.user,
        max_tokens=prompt.max_tokens,
    )


# --- The merged reply (D-3056.3) -----------------------------------------------------------


def is_dropping(group: ClusterGroup) -> bool:
    """A new `off_topic` group: its stories are dropped stories."""
    return group.existing is None and group.event_type == "off_topic"


def _fates(groups: Sequence[ClusterGroup]) -> dict[int, bool]:
    """Each grouped story's `n` and whether it is kept. The first group naming a story claims
    it, as `apply_cluster_decisions` reads the groups."""
    fates: dict[int, bool] = {}
    for g in groups:
        for n in g.story_indices:
            fates.setdefault(n, not is_dropping(g))
    return fates


def kept_numbers(groups: Sequence[ClusterGroup]) -> list[int]:
    """The kept stories' `n`, in order: every story in a group but a new `off_topic` one. An
    attach group counts as kept. A story in no group is neither."""
    return sorted(n for n, kept in _fates(groups).items() if kept)


def dropped_numbers(groups: Sequence[ClusterGroup]) -> set[int]:
    return {n for n, kept in _fates(groups).items() if not kept}


def extraction_prompt(cluster_user: str, kept: Sequence[int], max_tokens: int) -> Prompt:
    """Haiku's request: the grouping call's payload with only the kept new stories, under their
    original `n`. It keeps the existing events, which the grouping call is shown too and which
    say who was cast before (`joining: false`), but not how the new stories were grouped, so
    `joining` stays an independent check on the groups."""
    payload = json.loads(cluster_user)
    wanted = set(kept)
    user = {**payload, "new_stories": [s for s in payload["new_stories"] if s["n"] in wanted]}
    return Prompt(
        stable_prefix=split_extraction_instructions(),
        user=json.dumps(user),
        max_tokens=max_tokens,
    )


def parse_extraction(raw: str) -> dict[str, Any]:
    """`split`'s second reply as a JSON object, or `ExtractionParseError`. Its entries are read
    by production's parsers once merged; this only decides whether the reply parsed."""
    try:
        data = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError as exc:
        raise ExtractionParseError("the extraction reply is not JSON") from exc
    if not isinstance(data, dict):
        raise ExtractionParseError("the extraction reply is not a JSON object")
    return data


def merged_reply(grouping_raw: str, extraction: Mapping[str, Any] | None) -> str:
    """One reply of today's shape: the grouping reply's object with the extraction's
    `mentions` and `organisations` in place of its own. With no extraction (no kept story),
    both are empty. The grouping reply must parse: `parse_cluster_groups` decides that, and an
    unparseable one is returned as it is for `apply_cluster_decisions` to refuse."""
    try:
        data = json.loads(_extract_json_object(grouping_raw))
    except json.JSONDecodeError:
        return grouping_raw
    if not isinstance(data, dict):
        return grouping_raw
    extraction = extraction or {}
    data["mentions"] = extraction.get("mentions") or []
    data["organisations"] = extraction.get("organisations") or []
    return json.dumps(data, ensure_ascii=False)


def grouping_kept(grouping_raw: str, n_stories: int) -> list[int] | None:
    """The kept stories of a grouping reply, or None when it does not parse."""
    groups = parse_cluster_groups(grouping_raw, n_stories=n_stories)
    return None if groups is None else kept_numbers(groups)


# --- The cost by part (spec § *What is built*) ---------------------------------------------


def reply_parts(raw: str, n_stories: int, *, extraction_only: bool = False) -> dict[str, int]:
    """Characters of a reply's visible JSON by part: the event groups, and the extraction for
    kept and for dropped stories. Measured on each part re-serialised compactly, so the split
    does not depend on the model's whitespace. A reply that does not parse is all `unparsed`.
    `extraction_only` is `split`'s second reply: every story it names is kept."""
    try:
        data = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError:
        return {"unparsed": len(raw)}
    if not isinstance(data, dict):
        return {"unparsed": len(raw)}
    groups = parse_cluster_groups(raw, n_stories=n_stories) or []
    dropped = set() if extraction_only else dropped_numbers(groups)
    parts = {"groups": 0, "extraction_kept": 0, "extraction_dropped": 0}
    if not extraction_only:
        parts["groups"] = len(json.dumps(data.get("events", []), ensure_ascii=False))
    for key in ("mentions", "organisations"):
        for item in data.get(key) or []:
            size = len(json.dumps(item, ensure_ascii=False))
            n = item.get("n") if isinstance(item, dict) else None
            parts["extraction_dropped" if n in dropped else "extraction_kept"] += size
    return parts
