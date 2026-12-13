"""Score NEU-2744's proposed re-route check offline, without a model call or a database.

The check, as the ticket proposed it for `apply_cluster_decisions`: when a group attaches to an
existing casting event, take its stories' casting-beat mentions (`event_type == "casting"`,
department Acting or unstated), normalise them with `normalize_name`, and subtract the film's
recorded casting names (`recorded_subject_names`). If a name is left, send the reply's group
to the create branch, as if the model had asked for a new casting event. Reading every name,
it missed both thresholds (`docs/measurements/2026-12-03-neu-2744-casting-reroute.md`). Reading
only the names marked `joining: true` (NEU-2778), it cleared them and shipped
(`docs/measurements/2026-12-03-neu-2778-joining-replay.md`). This copy stays so both can be
rescored.

Two sources of mentions, the same 95 NEU-2741 decisions:

- default: the `old` replies (today's prompt) in
  `docs/measurements/2026-12-03-neu-2743-replies.jsonl.gz`, three runs. The reply's groups say
  which stories attach where, and `recorded_cast` grows inside a reply the way production's does:
  a casting event created or re-routed to earlier in the reply records its names first.
- `--production`: the mentions production itself wrote to `news.story_person` for the placed
  stories on the day. Production attached every over-merge and continuation decision, so the
  check is applied to each as one attach. The CSV's `run` column is 0 for these rows.

Scored against the decisions CSV: an over-merge with `later_signing = yes` should be re-routed,
a continuation or another over-merge should not. A new-event decision is a create in production;
in the replay, a re-route of the model's wrong attach on one counts as recovered.

`--subtract-tmdb` is the variant that also subtracts the film's TMDB cast as of the call.

`--wording new --joining` scores NEU-2778's candidate: the replies `replay_cluster_casting_rule.py
--candidate joining` wrote, with the check reading only the names a mention marks `joining: true`.
That is the check `apply_cluster_decisions` runs (`joining_names`). `--stage` adds its stale-stage
skip: with the output of `docs/measurements/2026-12-03-neu-2778-film-stage.sql`, an attach on a film
whose casting beats were stale on the day is `stale-kept`, never re-routed.
Every run also prints the mention yield: of the replies that attached an over-merge decision's
stories, how many placed stories carry a casting-beat mention at all, whatever `joining` says.
`decision-cast.jsonl` is the output of `docs/measurements/2026-12-03-neu-2744-decision-cast.sql`.
`payloads.jsonl` is Section E of `docs/measurements/2026-12-03-neu-2741-queries.sql`, as in
`replay_cluster_casting_rule.py`: the scorer reads each call's placed stories and the types of the
events it was shown.

    docker compose exec -T upmovies-backend python scripts/score_cluster_casting_reroute.py \\
        --cast docs/measurements/2026-12-03-neu-2744-decision-cast.jsonl --out reroute.csv \\
        < payloads.jsonl

Each run also prints where its decisions end (NEU-3012, D-3012.6): later signings ending as a
new casting event, re-routed or formed by the model itself, and continuation calls ending
attached, kept or stale-kept. Those two, not the re-routed counts, are what a benchmark arm is
judged on. `--labelled-only` drops a payload with no row in the decisions CSV, as the replay's
does.
"""

# ruff: noqa: E501  -- long print lines in a localdev diagnostic

import argparse
import csv
import datetime as dt
import json
import sys
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from replay_cluster_casting_rule import DECISIONS, Case, _load_cases, _read_raw, _reply_key

from upmovies.link.cluster import is_stale_stage, parse_cluster_groups, parse_cluster_mentions
from upmovies.news.subject_key import normalize_name

REPLIES = "docs/measurements/2026-12-03-neu-2743-replies.jsonl.gz"

DecisionKey = tuple[str, str, str, str]


@dataclass(frozen=True)
class Mention:
    story_index: int
    name: str
    department: str | None
    event_type: str | None
    joining: bool | None = None


def casting_names(
    mentions: Iterable[Mention], story_indices: Collection[int], *, joining_only: bool = False
) -> list[str]:
    """The casting-beat names these stories carry, normalised, first-named first. With
    `joining_only`, only those a mention marks `joining: true`."""
    names: dict[str, None] = {}
    for m in mentions:
        if m.story_index not in story_indices or m.event_type != "casting":
            continue
        if joining_only and m.joining is not True:
            continue
        if m.department is not None and m.department.casefold() != "acting":
            continue
        if name := normalize_name(m.name):
            names[name] = None
    return list(names)


@dataclass
class Verdict:
    """What the check did with one decision's stories."""

    # `rerouted`; `kept` (an attach to a casting event the check let stand); `model-new-casting`
    # (the model asked for a new casting event itself); `created` (`--production`: a new-event
    # decision, which production formed and the check never saw); `attach-other`; `new <type>`;
    # `divided`; `missing`; `unparsed`; `error`.
    label: str
    trigger: list[str] = field(default_factory=list)  # the unrecorded names that re-routed it
    named: list[str] = field(default_factory=list)  # every casting-beat name, recorded or not


@dataclass
class DecisionCast:
    recorded: set[str]
    mentions: list[Mention]  # production's, all placed stories as story 1


def _load_cast(path: str, *, with_tmdb: bool) -> dict[DecisionKey, DecisionCast]:
    out: dict[DecisionKey, DecisionCast] = {}
    with open(path) as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            recorded = set(r["recorded_cast"])
            if with_tmdb:
                recorded |= {normalize_name(n) for n in r["tmdb_cast"]}
            mentions = [
                Mention(1, m["name"], m["department"], m["event_type"])
                for m in r["production_mentions"]
            ]
            out[(r["set"], r["film"], r["run_day"], r["event"])] = DecisionCast(recorded, mentions)
    return out


def _load_stale(path: str | None) -> set[DecisionKey]:
    """The decisions whose film's casting beats were stale on the day, as `is_stale_stage`
    reads them. Empty without `--stage`, which scores the check without the skip."""
    if path is None:
        return set()
    stale: set[DecisionKey] = set()
    with open(path) as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            released = dt.date.fromisoformat(r["release_date"]) if r["release_date"] else None
            run_day = dt.date.fromisoformat(r["run_day"])
            if is_stale_stage("casting", r["status"], released, run_day):
                stale.add((r["set"], r["film"], r["run_day"], r["event"]))
    return stale


def _check(
    mentions: Iterable[Mention],
    indices: Collection[int],
    recorded: set[str],
    *,
    joining_only: bool = False,
    stale: bool = False,
) -> Verdict:
    if stale:
        return Verdict("stale-kept")
    named = casting_names(mentions, indices, joining_only=joining_only)
    left = [n for n in named if n not in recorded]
    return Verdict("rerouted" if left else "kept", trigger=left, named=named)


def reply_mentions(text: str, n_stories: int) -> list[Mention]:
    return [
        Mention(m.story_index, m.name_as_written, m.department, m.event_type, m.joining)
        for m in parse_cluster_mentions(text, n_stories=n_stories)
    ]


def attach_yield(case: Case, text: str | None) -> bool | None:
    """For a reply that attached this decision's stories to one existing event: whether those
    stories carry any casting-beat mention, `joining` aside. None for any other landing."""
    if text is None:
        return None
    n = len(case.payload["new_stories"])
    groups = parse_cluster_groups(text, n_stories=n)
    if groups is None:
        return None
    placed = set(case.placed)
    hits = [g for g in groups if placed & set(g.story_indices)]
    if len(hits) != 1 or hits[0].existing is None:
        return None
    return bool(casting_names(reply_mentions(text, n), placed))


def judge_reply(
    case: Case,
    text: str | None,
    recorded: set[str],
    *,
    joining_only: bool = False,
    stale: bool = False,
) -> Verdict:
    """The check applied to every group of one replayed reply, in order."""
    if text is None:
        return Verdict("error")
    n = len(case.payload["new_stories"])
    groups = parse_cluster_groups(text, n_stories=n)
    if groups is None:
        return Verdict("unparsed")
    mentions = reply_mentions(text, n)
    events = case.payload["existing_events"]
    recorded = set(recorded)
    assigned: set[int] = set()
    placed = set(case.placed)
    mine: list[Verdict] = []
    for g in groups:
        indices = [i for i in g.story_indices if i not in assigned]
        assigned.update(indices)
        if not indices:
            continue
        target = events[g.existing - 1] if g.existing and 1 <= g.existing <= len(events) else None
        if target is not None and target["type"] == "casting":
            v = _check(mentions, indices, recorded, joining_only=joining_only, stale=stale)
            recorded.update(v.trigger)
        elif target is not None:
            v = Verdict("attach-other")
        elif g.event_type == "casting":
            recorded.update(normalize_name(c) for c in (g.cast or []) if normalize_name(c))
            v = Verdict("model-new-casting")
        else:
            v = Verdict(f"new {g.event_type}")
        if placed & set(indices):
            mine.append(v)
    if not mine:
        return Verdict("missing")
    if len(mine) == 1:
        return mine[0]
    # The decision's stories went to more than one group: re-routed if any of them was.
    return next((v for v in mine if v.label == "rerouted"), Verdict("divided"))


def _wants_reroute(c: Case) -> bool:
    return c.set_name == "over-merge" and c.later_signing == "yes"


SETS = (
    ("over-merge, later signing (want: re-routed)", _wants_reroute),
    (
        "over-merge, not a signing (want: kept)",
        lambda c: c.set_name == "over-merge" and not _wants_reroute(c),
    ),
    ("continuation (want: kept)", lambda c: c.set_name == "continuation"),
    ("new-event (re-routed = a wrong attach recovered)", lambda c: c.set_name == "new-event"),
)


# Where a decision ends, by the verdicts that end it there (D-3012.6).
NEW_CASTING_ENDS = frozenset({"rerouted", "model-new-casting"})
ATTACHED_ENDS = frozenset({"kept", "stale-kept"})


def end_outcomes(
    cases: list[Case], got: dict[tuple[int, int], Verdict], rep: int
) -> tuple[tuple[int, int], tuple[int, int]]:
    """`(ended, of)` for later signings ending as a new casting event, and for continuation
    calls ending attached, in run `rep`."""
    later = [i for i, c in enumerate(cases) if _wants_reroute(c)]
    cont = [i for i, c in enumerate(cases) if c.set_name == "continuation"]
    return (
        (sum(got[(i, rep)].label in NEW_CASTING_ENDS for i in later), len(later)),
        (sum(got[(i, rep)].label in ATTACHED_ENDS for i in cont), len(cont)),
    )


def _report(
    cases: list[Case],
    got: dict[tuple[int, int], Verdict],
    runs: list[int],
    yields: dict[tuple[int, int], bool | None],
) -> None:
    for rep in runs:
        print(f"\n=== {'production' if rep == 0 else f'run {rep}'} ===")
        over = [yields.get((i, rep)) for i, c in enumerate(cases) if c.set_name == "over-merge"]
        attached = [y for y in over if y is not None]
        if attached:
            print(f"mention yield: {sum(attached)} of {len(attached)} over-merge attaches carry a casting-beat mention")
        (new_casting, n_later), (kept, n_cont) = end_outcomes(cases, got, rep)
        print(f"later signings ending as a new casting event: {new_casting} of {n_later}")
        print(f"continuation calls ending attached: {kept} of {n_cont}")
        for name, keep in SETS:
            idx = [i for i, c in enumerate(cases) if keep(c)]
            labels = Counter(got[(i, rep)].label for i in idx)
            print(f"{name:50} n={len(idx):2}  re-routed={labels['rerouted']:2}  {dict(sorted(labels.items()))}")
            if name.startswith("new-event"):
                continue
            for i in idx:
                c, v = cases[i], got[(i, rep)]
                if _wants_reroute(c) and v.label != "rerouted":
                    print(f"    not re-routed: {c.film} {c.run_day} — {v.label}; named {v.named}")
                if not _wants_reroute(c) and v.label == "rerouted":
                    print(f"    re-routed: {c.film} {c.run_day} — by {v.trigger}")


def main(args: argparse.Namespace) -> None:
    cases = _load_cases(
        [ln for ln in sys.stdin if ln.strip()], args.decisions, labelled_only=args.labelled_only
    )
    cast = _load_cast(args.cast, with_tmdb=args.subtract_tmdb)
    stale = _load_stale(args.stage)

    def key(c: Case) -> DecisionKey:
        return (c.set_name, c.film, c.run_day, c.event)

    got: dict[tuple[int, int], Verdict] = {}
    yields: dict[tuple[int, int], bool | None] = {}
    if args.production and args.joining:
        raise SystemExit("--joining reads replies: production's mentions carry no joining field")
    if args.production:
        runs = [0]
        for i, c in enumerate(cases):
            dc = cast[key(c)]
            # A new-event decision was a create in production: the check never ran on it.
            got[(i, 0)] = (
                Verdict("created")
                if c.set_name == "new-event"
                else _check(dc.mentions, {1}, dc.recorded, stale=key(c) in stale)
            )
    else:
        replies = _read_raw(args.replies)
        runs = list(range(1, max(k[-1] for k in replies) + 1))
        for rep in runs:
            for i, c in enumerate(cases):
                text = replies.get(_reply_key(c, args.wording, rep))
                got[(i, rep)] = judge_reply(
                    c, text, cast[key(c)].recorded, joining_only=args.joining, stale=key(c) in stale
                )
                yields[(i, rep)] = attach_yield(c, text)

    with open(args.out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["set_name", "film", "run_day", "event", "later_signing", "run", "verdict", "trigger", "named"])
        for rep in runs:
            for i, c in enumerate(cases):
                v = got[(i, rep)]
                w.writerow([c.set_name, c.film, c.run_day, c.event, c.later_signing, rep, v.label, "; ".join(v.trigger), "; ".join(v.named)])
    _report(cases, got, runs, yields)


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--cast", required=True, help="JSONL from ...-neu-2744-decision-cast.sql")
    p.add_argument("--out", required=True, help="per-decision CSV to write")
    p.add_argument(
        "--production",
        action="store_true",
        help="score production's own mentions (news.story_person) instead of the replies",
    )
    p.add_argument(
        "--subtract-tmdb",
        action="store_true",
        help="variant: also subtract the film's TMDB cast as of the call",
    )
    p.add_argument(
        "--joining",
        action="store_true",
        help="NEU-2778: re-route only on names a mention marks joining: true",
    )
    p.add_argument(
        "--stage",
        help="JSONL from ...-neu-2778-film-stage.sql: apply the shipped stale-stage skip",
    )
    p.add_argument("--replies", default=REPLIES)
    p.add_argument("--wording", default="old", help="which wording's replies to score")
    p.add_argument("--decisions", default=DECISIONS)
    p.add_argument(
        "--labelled-only",
        action="store_true",
        help="drop payloads with no row in the decisions CSV instead of exiting",
    )
    main(p.parse_args())
