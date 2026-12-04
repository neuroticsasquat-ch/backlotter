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
from dataclasses import dataclass
from typing import TextIO

from upmovies.config import get_settings
from upmovies.link.cluster import _INSTRUCTIONS, ClusterGroup, parse_cluster_groups
from upmovies.llm import CallLog, Gateway, Prompt, price, rates_for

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
    "holder of the role, a person leaving it. null for every mention whose \"event_type\" is not "
    '"casting". Like the rest of "mentions", report what the story says, whatever the events say.\n'
)
# The person contract's "evidence_span" bullet, which the field goes before; the organisation
# contract's names the organisation instead.
_PERSON_EVIDENCE_BULLET = (
    '- "evidence_span": a SHORT verbatim quote from the story — the sentence or clause that names '
    "the person."
)
_PERSON_SHAPE = '"title_mentioned": <other title or null>, "event_type": <type or null>, "evidence_span"'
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


def _load_cases(lines: list[str], decisions_path: str) -> list[Case]:
    with open(decisions_path, newline="") as fh:
        later = {
            (r["set_name"], r["film"], r["run_day"], r["event"]): r["later_signing"]
            for r in csv.DictReader(fh)
        }
    cases: list[Case] = []
    for line in lines:
        row = json.loads(line)
        key = (row["set"], row["film"], row["run_day"], row["event"])
        if key not in later:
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


async def _call_model(
    args: argparse.Namespace, cases: list[Case], wordings: dict[str, str]
) -> dict[ReplyKey, str | None]:
    """Send every (case, wording, run) once. A failed call is None, so one error does not
    discard a paid run."""
    settings = get_settings()
    rates = rates_for(args.provider, args.model)
    print(f"[cluster] provider={args.provider} model={args.model}", file=sys.stderr)
    sem = asyncio.Semaphore(args.concurrency)
    cost = 0.0

    async with Gateway(settings, overrides={"cluster": args.provider}) as gw:
        completer = gw.for_stage("cluster")

        async def run_one(case: Case, wording: str, rep: int) -> str | None:
            nonlocal cost
            prompt = Prompt(
                stable_prefix=wordings[wording],
                user=json.dumps(case.payload),
                max_tokens=settings.link_cluster_max_tokens,
            )
            async with sem:
                try:
                    res = await completer.complete_call(
                        model=args.model, prompt=prompt, calls=CallLog()
                    )
                except Exception as exc:
                    print(f"error: {case.film} {case.run_day} {wording}: {exc!r}", file=sys.stderr)
                    return None
            cost += price(res.usage, rates, batch=False)
            return res.text

        jobs = [
            (case, wording, rep)
            for rep in range(1, args.repeats + 1)
            for case in cases
            for wording in wordings
        ]
        texts = await asyncio.gather(*(run_one(c, w, r) for c, w, r in jobs))
    print(f"cost: ${cost:.4f} over {len(jobs)} calls", file=sys.stderr)
    return {_reply_key(c, w, r): t for (c, w, r), t in zip(jobs, texts, strict=True)}


def _write_raw(path: str, replies: dict[ReplyKey, str | None]) -> None:
    fields = ("set", "film", "run_day", "event", "wording", "rep")
    with _open_text(path, write=True) as fh:
        for key, text in replies.items():
            if text is not None:
                fh.write(json.dumps({**dict(zip(fields, key, strict=True)), "text": text}) + "\n")


def _read_raw(path: str) -> dict[ReplyKey, str | None]:
    with _open_text(path, write=False) as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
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


def _report(cases, wordings, repeats, got) -> None:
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


async def main(args: argparse.Namespace) -> None:
    cases = _load_cases([ln for ln in sys.stdin if ln.strip()], args.decisions)
    wordings: list[str] = args.wordings
    if args.rescore:
        # Scoring reads only the replies, so no wording is built: a candidate that has since
        # shipped can still be rescored.
        replies = _read_raw(args.rescore)
        repeats = max(key[-1] for key in replies)
    else:
        every = {"old": _INSTRUCTIONS, "new": _candidate_instructions(args.candidate)}
        replies = await _call_model(args, cases, {w: every[w] for w in wordings})
        repeats = args.repeats
        if args.raw:
            _write_raw(args.raw, replies)
    got = {
        _reply_key(c, w, r): _land(c, replies.get(_reply_key(c, w, r)))
        for r in range(1, repeats + 1)
        for c in cases
        for w in wordings
    }
    _write_csv(args.out, cases, wordings, repeats, got)
    _report(cases, wordings, repeats, got)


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
    p.add_argument("--candidate", choices=sorted(CANDIDATES), default="casting-rule")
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
