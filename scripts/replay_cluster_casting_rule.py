"""Replay NEU-2741's cluster decisions under the current prompt and a candidate one (NEU-2743).

NEU-2741 rebuilt, from the tables `build_cluster_request` reads, what the cluster stage was shown
on 95 decisions (92 distinct calls) and read each by hand into
`docs/measurements/2026-12-03-neu-2741-decisions.csv`. Section E of its query file prints each
one as the JSON payload the model was sent. This script sends every payload twice: as `old`, with
`_INSTRUCTIONS` as production runs it, and as `new`, with one of two candidates (`--candidate`):

- `casting-rule` (NEU-2743, the default): the casting paragraph NEU-483 wrote, swapped for
  `_CANDIDATE_CASTING_RULE` below.
- `joining` (NEU-2778): the mentions contract gains a `joining` field, `_JOINING_FIELD` below,
  that says which performers a casting story reports as newly joining. It changes extraction
  only, so grouping is scored as before, and
  `score_cluster_casting_reroute.py --wording new --joining` scores what it is for. It cleared
  and shipped (`2026-12-03-neu-2778-joining-replay.md`), so `_INSTRUCTIONS` now carries it and
  this candidate refuses to run; `--rescore` still reads its replies.

`--wordings new` sends only the candidate, for half the cost. It scores where the decision's
stories land against what that CSV says is right:

- `over-merge` with `later_signing = yes`: a NEW casting event.
- `over-merge` with `later_signing = no`, and `continuation`: an attach to the event production
  attached them to.
- `new-event`: a new event of any type but `off_topic`.

NEU-2743's candidate did not clear its thresholds and never shipped
(`docs/measurements/2026-12-03-neu-2743-casting-rule-replay.md`). To try another wording, edit
a candidate and run again.

Read-only: nothing is written to the database. It calls a model, so it costs money (about $0.50
per repeat of both wordings on the production pair, $0.25 for one). That pair is the default because a number about another
model is a number about a model nobody runs (`upmovies.llm.offline`).

    docker exec -i tbc_postgresql_db psql -U root -d upmovies -q \\
        < docs/measurements/2026-12-03-neu-2741-queries.sql | grep '^{' > payloads.jsonl
    docker compose exec -T upmovies-backend python scripts/replay_cluster_casting_rule.py \\
        --repeats 3 --out replay.csv < payloads.jsonl

**As a benchmark arm** (NEU-3012). Only the wordings `--wordings` names are built, so
`--wordings old` runs whatever `--candidate` says. `--labelled-only` drops a payload with no row
in the decisions CSV instead of exiting: Section E, run today, also returns decisions made after
the hand reading. The first line on stdout is the arm, each `--raw` row carries the call's
fields (`upmovies.llm.offline.call_row`), and each run ends with its call summary.

**A cheaper-extraction arm** (NEU-3056, D-3056.8). `--arm skip` or `--arm split` builds `new` as
that arm's edit of `_INSTRUCTIONS` (`cluster_extraction_arms.py`) in place of a candidate. Under
`split` each grouping reply that keeps a story is followed by the extraction call on
`--extract-model` (Haiku 5.5), and the reply kept and written is the two merged, which
`score_cluster_casting_reroute.py --wording new --joining` reads unchanged. Each `--raw` row then
also carries the second call's fields under `extract`:

    python scripts/replay_cluster_casting_rule.py --arm split --wordings new --labelled-only \
        --provider anthropic --model claude-opus-5-5 --raw split.jsonl.gz --out split.csv \
        < payloads.jsonl
"""

# ruff: noqa: E501  -- long print lines in a localdev diagnostic

import argparse
import asyncio
import csv
import gzip
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Protocol, TextIO

from upmovies.config import get_settings
from upmovies.link.cluster import _INSTRUCTIONS, ClusterGroup, parse_cluster_groups
from upmovies.llm import CallLog, CallResult, Gateway, Prompt
from upmovies.llm.offline import Arm, call_row, resolve_arm, summarize_calls

try:
    from scripts import cluster_extraction_arms as arms
except ModuleNotFoundError:  # run by path: `scripts/` is sys.path[0]
    import cluster_extraction_arms as arms  # pyright: ignore[reportMissingImports]

DECISIONS = "docs/measurements/2026-12-03-neu-2741-decisions.csv"

# The paragraph of `_INSTRUCTIONS` the candidate replaces: from its opening words to the blank
# line that ends it.
_CASTING_PARAGRAPH = re.compile(r"The same applies to casting.*?\n\n", re.S)

# NEU-2743's candidate: the test is who a story reports as newly joining, not who it names.
_CANDIDATE_CASTING_RULE = (
    "The same applies to casting, where the beat is a SIGNING: a performer, or performers "
    "announced together, joining the film. Attach a new story to an EXISTING casting event only "
    "when it reports that same signing again — another outlet, a repeat report, or a reaction or "
    "follow-up to it. A story that reports a performer joining who is not already in that event is "
    'a NEW casting event, even when it also names the cast announced earlier ("joins X", "opposite '
    'X", "previously announced", "rounds out the cast"). Decide by who the story reports as newly '
    "joining, never by who it merely names.\n\n"
)


# NEU-2778's candidate: a field on each person mention, inserted after the person contract's
# "event_type" bullet and into its line of the output shape. Extraction, not a grouping judgement.
_JOINING_FIELD = (
    '- "joining": for a mention whose "event_type" is "casting" ONLY. true when the story reports '
    "THIS person newly joining THIS film on that beat: cast, signed, set to star, added to the "
    "cast. false for anyone else that casting story names: a performer announced earlier, a lead "
    "the story recaps, a person reacting to or criticising the casting, a relative, an earlier "
    'holder of the role, a person leaving it. null for every mention whose "event_type" is not '
    '"casting". Like the rest of "mentions", report what the story says, whatever the events say.\n'
)
# The person contract's "evidence_span" bullet, which the field goes before; the organisation
# contract's names the organisation instead.
_PERSON_EVIDENCE_BULLET = (
    '- "evidence_span": a SHORT verbatim quote from the story — the sentence or clause that names '
    "the person."
)
_PERSON_SHAPE = (
    '"title_mentioned": <other title or null>, "event_type": <type or null>, "evidence_span"'
)
_JOINING_SHAPE = (
    '"title_mentioned": <other title or null>, "event_type": <type or null>, '
    '"joining": true | false | null, "evidence_span"'
)


def _replace_once(text: str, old: str, new: str, what: str) -> str:
    if (n := text.count(old)) != 1:
        raise SystemExit(f"expected one {what} in _INSTRUCTIONS, found {n}")
    return text.replace(old, new)


def _casting_rule_instructions() -> str:
    new, n = _CASTING_PARAGRAPH.subn(lambda _: _CANDIDATE_CASTING_RULE, _INSTRUCTIONS)
    if n != 1:
        raise SystemExit(f"expected one casting paragraph in _INSTRUCTIONS, found {n}")
    return new


def _joining_instructions() -> str:
    if '"joining"' in _INSTRUCTIONS:
        raise SystemExit("_INSTRUCTIONS already carries the joining candidate: nothing to compare")
    new = _replace_once(
        _INSTRUCTIONS,
        _PERSON_EVIDENCE_BULLET,
        _JOINING_FIELD + _PERSON_EVIDENCE_BULLET,
        "person evidence_span bullet",
    )
    # The organisation contract's shape lacks "department", so only the person line matches.
    return _replace_once(
        new,
        '"department": <department or null>, ' + _PERSON_SHAPE,
        '"department": <department or null>, ' + _JOINING_SHAPE,
        "person mention shape",
    )


CANDIDATES = {"casting-rule": _casting_rule_instructions, "joining": _joining_instructions}


def _candidate_instructions(name: str) -> str:
    new = CANDIDATES[name]()
    if new == _INSTRUCTIONS:
        raise SystemExit(f"_INSTRUCTIONS already carries the {name} candidate: nothing to compare")
    return new


@dataclass
class Case:
    set_name: str
    film: str
    run_day: str
    event: str
    later_signing: str
    was_existing: int | None
    placed: list[int]
    payload: dict

    @property
    def expects_new(self) -> bool:
        if self.set_name == "new-event":
            return True
        return self.set_name == "over-merge" and self.later_signing == "yes"

    def expected(self) -> str:
        if self.set_name == "new-event":
            return "new"
        return "new casting" if self.expects_new else f"attach #{self.was_existing}"


def _load_cases(
    lines: list[str], decisions_path: str, *, labelled_only: bool = False
) -> list[Case]:
    """The payloads as cases. A payload with no row in the decisions CSV exits, unless
    `labelled_only`, which drops it and says how many were dropped."""
    with open(decisions_path, newline="") as fh:
        later = {
            (r["set_name"], r["film"], r["run_day"], r["event"]): r["later_signing"]
            for r in csv.DictReader(fh)
        }
    cases: list[Case] = []
    dropped = 0
    for line in lines:
        row = json.loads(line)
        key = (row["set"], row["film"], row["run_day"], row["event"])
        if key not in later:
            if labelled_only:
                dropped += 1
                continue
            raise SystemExit(f"payload {key} has no row in {decisions_path}")
        cases.append(
            Case(
                set_name=row["set"],
                film=row["film"],
                run_day=row["run_day"],
                event=row["event"],
                later_signing=later[key],
                was_existing=row["was_existing"],
                placed=row["placed"],
                payload=row["payload"],
            )
        )
    if labelled_only:
        print(
            f"--labelled-only: dropped {dropped} payload(s) with no row in {decisions_path}, "
            f"kept {len(cases)}",
            file=sys.stderr,
        )
    return cases


@dataclass
class Landing:
    """Where one decision's stories landed in one reply."""

    # `attach #k`, `new <type>`, `divided` (more than one group), `missing` (in no group),
    # `unparsed`, or `error` (the call failed).
    label: str
    # The landing group's `cast`, when the stories landed in one group.
    cast: list[str] | None
    # Whether any of the stories is in a NEW casting group, divided or not: for a continuation
    # call, the case the create branch would drop as `casting-recorded`.
    in_new_casting: bool


def outcome(groups: list[ClusterGroup] | None, placed: list[int]) -> Landing:
    if groups is None:
        return Landing("unparsed", None, False)
    hits = [g for g in groups if set(g.story_indices) & set(placed)]
    in_new_casting = any(g.existing is None and g.event_type == "casting" for g in hits)
    if not hits:
        return Landing("missing", None, False)
    if len(hits) > 1:
        # Not "split": that is the glossary's **Split beat**, one beat recorded as two events.
        return Landing("divided", None, in_new_casting)
    g = hits[0]
    label = f"attach #{g.existing}" if g.existing is not None else f"new {g.event_type}"
    return Landing(label, g.cast, in_new_casting)


def correct(case: Case, label: str) -> bool:
    if case.set_name == "new-event":
        return label.startswith("new ") and label != "new off_topic"
    return label == case.expected()


# A reply is keyed by its decision and by which wording and which run produced it.
ReplyKey = tuple[str, str, str, str, str, int]


def _reply_key(case: Case, wording: str, rep: int) -> ReplyKey:
    return (case.set_name, case.film, case.run_day, case.event, wording, rep)


def _open_text(path: str, *, write: bool) -> TextIO:
    """Open a replies file as text, gzipped when its name ends `.gz`."""
    if path.endswith(".gz"):
        return gzip.open(path, "wt") if write else gzip.open(path, "rt")
    return open(path, "w" if write else "r")


class _Completer(Protocol):
    async def complete_call(self, *, model: str, prompt: Prompt, calls: CallLog) -> CallResult: ...


async def split_reply(
    completer: _Completer,
    *,
    grouping: CallResult,
    payload: dict[str, Any],
    extract_model: str,
    max_tokens: int,
) -> tuple[CallResult, CallResult | None]:
    """`split`'s second call for one grouping reply, and the grouping result with the merged
    text (NEU-3056, D-3056.3). A grouping reply that failed or does not parse is returned as it
    is, and one keeping no story makes no second call. A second reply that does not parse, or a
    failed second call, leaves the grouping text unmerged and its `parse_ok` False, so the
    scorer reads the decision as production would: nothing applied."""
    n = len(payload["new_stories"])
    kept = arms.grouping_kept(grouping.text, n) if grouping.ok else None
    if kept is None:
        return grouping, None
    if not kept:
        return replace(grouping, text=arms.merged_reply(grouping.text, None)), None
    calls = CallLog()
    prompt = arms.extraction_prompt(json.dumps(payload), kept, max_tokens)
    try:
        extract = await completer.complete_call(model=extract_model, prompt=prompt, calls=calls)
    except Exception as exc:
        print(f"error: extraction: {exc!r}", file=sys.stderr)
        failed = calls.results[-1] if calls.results else CallResult(ok=False)
        return replace(grouping, text="", parse_ok=False), failed
    try:
        data = arms.parse_extraction(extract.text)
    except arms.ExtractionParseError:
        calls.set_parse_ok(False)
        return replace(grouping, text="", parse_ok=False), calls.results[-1]
    calls.set_parse_ok(True)
    return replace(grouping, text=arms.merged_reply(grouping.text, data)), calls.results[-1]


async def _call_model(
    args: argparse.Namespace,
    arm: Arm,
    cases: list[Case],
    wordings: dict[str, str],
    extracts: dict[ReplyKey, CallResult] | None = None,
) -> dict[ReplyKey, CallResult]:
    """Send every (case, wording, run) once. A failed call is kept as its failed `CallResult`,
    so one error does not discard a paid run. `parse_ok` is stamped as production stamps it.

    Under `--arm split` each `new` reply is merged with its extraction call (`split_reply`),
    whose result goes into `extracts` under the same key."""
    settings = get_settings()
    sem = asyncio.Semaphore(args.concurrency)
    split = getattr(args, "arm", None) == "split"

    async with Gateway(settings, overrides={"cluster": arm.provider}) as gw:
        completer = gw.for_stage("cluster")

        async def run_one(case: Case, wording: str, rep: int) -> CallResult:
            prompt = Prompt(
                stable_prefix=wordings[wording],
                user=json.dumps(case.payload),
                max_tokens=settings.link_cluster_max_tokens,
            )
            calls = CallLog()
            async with sem:
                try:
                    res = await completer.complete_call(model=arm.model, prompt=prompt, calls=calls)
                except Exception as exc:
                    print(f"error: {case.film} {case.run_day} {wording}: {exc!r}", file=sys.stderr)
                    return calls.results[-1] if calls.results else CallResult(ok=False)
                n = len(case.payload["new_stories"])
                calls.set_parse_ok(parse_cluster_groups(res.text, n_stories=n) is not None)
                result = calls.results[-1]
                if split and wording == "new":
                    result, extract = await split_reply(
                        completer,
                        grouping=result,
                        payload=case.payload,
                        extract_model=args.extract_model,
                        max_tokens=settings.link_cluster_max_tokens,
                    )
                    if extract is not None and extracts is not None:
                        extracts[_reply_key(case, wording, rep)] = extract
            return result

        jobs = [
            (case, wording, rep)
            for rep in range(1, args.repeats + 1)
            for case in cases
            for wording in wordings
        ]
        results = await asyncio.gather(*(run_one(c, w, r) for c, w, r in jobs))
    cost = summarize_calls(results, arm.rates).cost_usd
    print(f"cost: ${cost:.4f} over {len(jobs)} calls", file=sys.stderr)
    return {_reply_key(c, w, r): res for (c, w, r), res in zip(jobs, results, strict=True)}


_KEY_FIELDS = ("set", "film", "run_day", "event", "wording", "rep")


def _write_raw(
    path: str,
    arm: Arm,
    results: dict[ReplyKey, CallResult],
    extracts: dict[ReplyKey, CallResult] | None = None,
    extract_arm: Arm | None = None,
) -> None:
    """One row per call, failed ones included with `text: null`, which `_read_raw` reads back
    as an `error` landing. Under `--arm split` a row also carries its extraction call's fields
    under `extract`, null where none was made."""
    rates = arm.rates
    with _open_text(path, write=True) as fh:
        for key, res in results.items():
            row = {**dict(zip(_KEY_FIELDS, key, strict=True)), **call_row(res, rates)}
            if extracts is not None and extract_arm is not None:
                extract = extracts.get(key)
                row["extract"] = None if extract is None else call_row(extract, extract_arm.rates)
            fh.write(json.dumps(row) + "\n")


def _read_raw(path: str) -> dict[ReplyKey, str | None]:
    with _open_text(path, write=False) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    # Rows written since NEU-3012 carry the call's fields too, and a failed call as
    # `text: null`; only the key and the text are read, so old and new files read alike.
    return {
        (r["set"], r["film"], r["run_day"], r["event"], r["wording"], r["rep"]): r["text"]
        for r in rows
    }


def _land(case: Case, text: str | None) -> Landing:
    if text is None:
        return Landing("error", None, False)
    n = len(case.payload["new_stories"])
    return outcome(parse_cluster_groups(text, n_stories=n), case.placed)


def _write_csv(path, cases, wordings, repeats, got) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        header = ["set_name", "film", "run_day", "event", "later_signing", "expected", "rep"]
        for wording in wordings:
            header += [wording, f"{wording}_cast", f"{wording}_in_new_casting"]
        w.writerow(header)
        for rep in range(1, repeats + 1):
            for c in cases:
                row = [c.set_name, c.film, c.run_day, c.event, c.later_signing, c.expected(), rep]
                for wording in wordings:
                    land = got[_reply_key(c, wording, rep)]
                    row += [
                        land.label,
                        "; ".join(land.cast or []),
                        "yes" if land.in_new_casting else "no",
                    ]
                w.writerow(row)


def _report(cases, wordings, repeats, got, summaries: dict[int, str] | None = None) -> None:
    sets = (
        (
            "over-merge, later signing (want: new casting)",
            lambda c: c.set_name == "over-merge" and c.later_signing == "yes",
        ),
        (
            "over-merge, not a signing (want: attach)",
            lambda c: c.set_name == "over-merge" and c.later_signing != "yes",
        ),
        ("new-event (want: a new event)", lambda c: c.set_name == "new-event"),
        ("continuation (want: attach)", lambda c: c.set_name == "continuation"),
    )
    for rep in range(1, repeats + 1):
        print(f"\n=== run {rep} ===")

        def label(c: Case, wording: str, rep: int = rep) -> Landing:
            return got[_reply_key(c, wording, rep)]

        for name, keep in sets:
            subset = [c for c in cases if keep(c)]
            line = [f"{name:48} n={len(subset):2}"]
            for wording in wordings:
                ok = sum(correct(c, label(c, wording).label) for c in subset)
                line.append(f"{wording}={ok:2}")
            print("  ".join(line))
        later = [c for c in cases if c.set_name == "over-merge" and c.later_signing == "yes"]
        for wording in wordings:
            lenient = sum(label(c, wording).in_new_casting for c in later)
            print(
                f"  {wording}: later signings with a story in a new casting group, divided or not: {lenient}"
            )
            wrong = [c for c in cases if not correct(c, label(c, wording).label)]
            kinds = Counter(label(c, wording).label.split(" #")[0] for c in wrong)
            print(f"  {wording} misses by outcome: {dict(kinds)}")
            for c in wrong:
                print(
                    f"    {wording}: {c.set_name:12} {c.film} {c.run_day} — want {c.expected()}, got {label(c, wording).label}"
                )
            leaks = [
                c
                for c in cases
                if c.set_name == "continuation" and label(c, wording).in_new_casting
            ]
            print(
                f"  {wording}: continuation calls with a story in a new casting group: "
                f"{', '.join(f'{c.film} {c.run_day}' for c in leaks) or 'none'}"
            )
        if summaries is not None:
            print(f"  calls:\n{summaries[rep]}")


def _build_wordings(candidate: str, wordings: list[str], arm: str | None = None) -> dict[str, str]:
    """Only the wordings asked for: a candidate that has shipped refuses to build, and a run
    of `old` alone must not need it. With a NEU-3056 `arm`, `new` is that arm's edit of
    `_INSTRUCTIONS` in place of the candidate."""

    def new() -> str:
        if arm is not None:
            return arms.arm_instructions(arm, _INSTRUCTIONS)
        return _candidate_instructions(candidate)

    every = {"old": lambda: _INSTRUCTIONS, "new": new}
    return {w: every[w]() for w in wordings}


async def main(args: argparse.Namespace) -> None:
    cases = _load_cases(
        [ln for ln in sys.stdin if ln.strip()], args.decisions, labelled_only=args.labelled_only
    )
    wordings: list[str] = args.wordings
    summaries: dict[int, str] | None = None
    if args.rescore:
        # Scoring reads only the replies, so no wording is built: a candidate that has since
        # shipped can still be rescored.
        replies = _read_raw(args.rescore)
        repeats = max(key[-1] for key in replies)
    else:
        built = _build_wordings(args.candidate, wordings, args.arm)
        arm = resolve_arm(get_settings(), "cluster", args.provider, args.model)
        print(arm.label())
        extracts: dict[ReplyKey, CallResult] | None = None
        extract_arm: Arm | None = None
        if args.arm == "split":
            if arm.provider != "anthropic":
                raise SystemExit("--arm split rides the extraction call on Anthropic: --provider")
            extract_arm = resolve_arm(get_settings(), "cluster", arm.provider, args.extract_model)
            extracts = {}
        results = await _call_model(args, arm, cases, built, extracts)
        repeats = args.repeats
        if extracts is not None and extract_arm is not None:
            cost = summarize_calls(extracts.values(), extract_arm.rates).cost_usd
            print(f"extraction cost: ${cost:.4f} over {len(extracts)} calls", file=sys.stderr)
        if args.raw:
            _write_raw(args.raw, arm, results, extracts, extract_arm)
        replies = {k: (r.text if r.ok else None) for k, r in results.items()}
        summaries = {
            rep: summarize_calls(
                (r for k, r in results.items() if k[-1] == rep), arm.rates
            ).format()
            for rep in range(1, repeats + 1)
        }
    got = {
        _reply_key(c, w, r): _land(c, replies.get(_reply_key(c, w, r)))
        for r in range(1, repeats + 1)
        for c in cases
        for w in wordings
    }
    _write_csv(args.out, cases, wordings, repeats, got)
    _report(cases, wordings, repeats, got, summaries)


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--out", required=True, help="per-decision CSV to write")
    p.add_argument("--raw", help="write every reply to this JSONL (gzipped if it ends .gz)")
    p.add_argument(
        "--rescore", metavar="RAW", help="score the replies in RAW (from --raw); call no model"
    )
    p.add_argument("--decisions", default=DECISIONS)
    p.add_argument(
        "--labelled-only",
        action="store_true",
        help="drop payloads with no row in the decisions CSV instead of exiting",
    )
    p.add_argument("--candidate", choices=sorted(CANDIDATES), default="casting-rule")
    p.add_argument(
        "--arm",
        choices=("skip", "split"),
        default=None,
        help="build `new` as a NEU-3056 cheaper-extraction arm instead of --candidate",
    )
    p.add_argument(
        "--extract-model",
        default="claude-haiku-5-5",
        help="--arm split: the extraction call's model (D-3056.2)",
    )
    p.add_argument(
        "--wordings",
        nargs="+",
        choices=("old", "new"),
        default=["old", "new"],
        help="which wordings to send or rescore (default both)",
    )
    # Production's pair (docker-compose.prod.yml), not the dev container's settings, which pin
    # every stage to Anthropic.
    p.add_argument("--provider", default="deepinfra")
    p.add_argument("--model", default="deepseek-ai/DeepSeek-V4-Pro")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--concurrency", type=int, default=6)
    asyncio.run(main(p.parse_args()))
