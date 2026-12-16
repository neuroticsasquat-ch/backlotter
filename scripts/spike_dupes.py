"""Settle near-duplicate stories without a cluster call (NEU-3045, spec
`docs/specs/NEU-3045-near-duplicate-cluster-pre-step.md`).

No model call, no database and no ML library. The sentence encoders' vectors come from
`task ml:run -- embed` (`spike_ml.embed`), and the cosine of two of them is arithmetic here.
Run it in the container:

    task shell
    python scripts/spike_dupes.py measure --rows spike-data/training.jsonl \
        --labels spike-data/training.labels.3039.jsonl \
        --events spike-data/training.events.3039.jsonl \
        --news-scores spike-data/ml/news.scores.jsonl \
        --vectors minilm=spike-data/dupes/training.minilm.vectors.jsonl \
        --vectors bge-small=spike-data/dupes/training.bge-small.vectors.jsonl \
        --out spike-data/dupes/measure.json [--settings-out <frozen settings file>]

**`measure`** reads the four training weeks only (2026-11-09 to 2026-12-07) and refuses a row
from the hold-out. The population is the stories at or over the news classifier's cut-off that
are labelled about a film (D-3045.6); a batch is one film and one `day`. For each measure
(D-3045.3) and each case (D-3045.2) it settles the stories by one rule (`settle`, D-3045.4),
scores each settled story against the story it followed (`verdict`, D-3045.5), picks the
threshold out of week and pools the four folds, and says whether the case meets the replay
bar (D-3045.6). `--settings-out` writes the frozen settings of the cases that pass, the file
the freeze commit holds (D-3045.7); with none passing it writes nothing, and the spike ends.
"""

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from itertools import combinations
from math import sqrt
from pathlib import Path
from typing import Any, Literal

# The news classifier's cut-off, the one `scripts/replay_arrangement.py` and the inference
# service use (NEU-3037; `NEWS_CUTOFF` there).
NEWS_CUTOFF = 0.05117
TRAINING_START = date(2026, 11, 9)
TRAINING_WEEKS = 4
HOLD_OUT_START = date(2026, 12, 7)
EVENT_WINDOW_DAYS = 14
SHINGLE = 4
BAR_SHARE = 0.10
BAR_PRECISION = 0.95
GRID = tuple(i / 100 for i in range(101))
type Case = Literal["batch", "event"]
type Verdict = Literal["right", "wrong", "unscored"]

CASES: tuple[Case, ...] = ("batch", "event")
JACCARD = "jaccard"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Split on newlines only: `splitlines` also breaks on U+2028, which story text holds."""
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


@dataclass(frozen=True)
class Story:
    url: str
    story_id: str
    film_id: str
    day: date
    at: datetime
    text: str
    should_publish: bool
    event: str | None  # its true event, when it should publish

    @property
    def week(self) -> int:
        return (self.day - TRAINING_START).days // 7


@dataclass(frozen=True)
class Settled:
    story: Story
    case: Case
    followed: Story
    similarity: float


Similarity = Callable[[Story, Story], float]


# --- Text and similarity ------------------------------------------------------------------

_PUNCT = re.compile(r"[^\w\s]")
_SPACE = re.compile(r"\s+")


def dupe_text(row: Mapping[str, Any]) -> str:
    """The headline, a space and the dek (D-3045.3), as `spike_ml.embed` reads it."""
    dek = row.get("dek") or ""
    return f"{row['title']} {dek}" if dek else row["title"]


def normalize_text(text: str) -> str:
    """Lower-cased, with accents and punctuation removed and runs of space made one."""
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).casefold()
    return _SPACE.sub(" ", _PUNCT.sub("", folded)).strip()


def shingles(text: str) -> frozenset[str]:
    """The character 4-shingles of the normalised text."""
    n = normalize_text(text)
    if len(n) <= SHINGLE:
        return frozenset({n})
    return frozenset(n[i : i + SHINGLE] for i in range(len(n) - SHINGLE + 1))


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def cosine(u: Sequence[float], v: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(u, v, strict=True))
    norm = sqrt(sum(x * x for x in u)) * sqrt(sum(y * y for y in v))
    return dot / norm if norm else 0.0


def cached(pair: Callable[[str, str], float]) -> Callable[[Story, Story], float]:
    """A similarity memoised on the unordered pair of URLs."""
    memo: dict[tuple[str, str], float] = {}

    def similarity(a: Story, b: Story) -> float:
        key = (a.url, b.url) if a.url < b.url else (b.url, a.url)
        if key not in memo:
            memo[key] = pair(*key)
        return memo[key]

    return similarity


def jaccard_similarity(stories: Iterable[Story]) -> Similarity:
    sets = {s.url: shingles(s.text) for s in stories}
    return cached(lambda a, b: jaccard(sets[a], sets[b]))


def cosine_similarity(vectors: Mapping[str, Sequence[float]]) -> Similarity:
    return cached(lambda a, b: cosine(vectors[a], vectors[b]))


# --- The rule (D-3045.4) and its score (D-3045.5) -----------------------------------------


def _best(story: Story, others: Sequence[Story], similarity: Similarity) -> tuple[Story, float]:
    """The most similar of `others`, the first of them on a tie."""
    best, score = others[0], similarity(story, others[0])
    for other in others[1:]:
        s = similarity(story, other)
        if s > score:
            best, score = other, s
    return best, score


def settle(
    batch: Sequence[Story],
    earlier: Sequence[Story],
    similarity: Similarity,
    *,
    batch_at: float | None,
    event_at: float | None,
) -> tuple[list[Story], list[Settled]]:
    """One batch's representatives and settled stories (D-3045.4).

    The stories are taken by publication time, then story id. With `event_at`, a story whose
    best match among `earlier` (stories already in the film's events, at most 14 days older)
    is at or over it attaches to that story's event. Otherwise, with `batch_at`, a story whose
    best match among the representatives so far is at or over it follows that one. Otherwise
    it is a representative. A settled story is never matched, so matches cannot chain."""
    representatives: list[Story] = []
    settled: list[Settled] = []
    for story in sorted(batch, key=lambda s: (s.at, s.story_id)):
        if event_at is not None:
            near = [e for e in earlier if (story.day - e.day).days <= EVENT_WINDOW_DAYS]
            if near:
                followed, score = _best(story, near, similarity)
                if score >= event_at:
                    settled.append(Settled(story, "event", followed, score))
                    continue
        if batch_at is not None and representatives:
            followed, score = _best(story, representatives, similarity)
            if score >= batch_at:
                settled.append(Settled(story, "batch", followed, score))
                continue
        representatives.append(story)
    return representatives, settled


def verdict(s: Settled) -> Verdict:
    """Right when both stories are in the same true event; wrong when their events differ or
    exactly one should publish; unscored when neither should, since the outcome is the same
    either way. An `event` story always follows one in a true event (D-3045.5)."""
    a, b = s.story, s.followed
    if a.should_publish and b.should_publish:
        return "right" if a.event is not None and a.event == b.event else "wrong"
    if a.should_publish or b.should_publish:
        return "wrong"
    return "unscored"


def error_kind(s: Settled) -> str:
    return "different event" if s.story.should_publish and s.followed.should_publish else "mixed"


@dataclass(frozen=True)
class Tally:
    settled: int
    right: int
    wrong: int
    unscored: int

    @property
    def precision(self) -> float | None:
        scored = self.right + self.wrong
        return self.right / scored if scored else None

    def as_dict(self, population: int | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "settled": self.settled,
            "right": self.right,
            "wrong": self.wrong,
            "unscored": self.unscored,
            "precision": _r(self.precision),
        }
        if population:
            out["share"] = round(self.settled / population, 4)
        return out


def tally(settled: Iterable[Settled]) -> Tally:
    counts = Counter(verdict(s) for s in settled)
    n = sum(counts.values())
    return Tally(n, counts["right"], counts["wrong"], counts["unscored"])


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


# --- The population -----------------------------------------------------------------------


def population(
    rows: Sequence[Mapping[str, Any]],
    labels: Mapping[str, Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    news: Mapping[str, float],
    cutoff: float = NEWS_CUTOFF,
) -> list[Story]:
    """The training weeks' stories at or over the news cut-off and labelled about a film
    (D-3045.6). Refuses a row from the hold-out."""
    late = [r["url"] for r in rows if date.fromisoformat(r["day"]) >= HOLD_OUT_START]
    if late:
        raise SystemExit(f"{len(late)} rows are from the hold-out, which measure never reads")
    event_of = {
        u: f"{e['film_id']}:{e['event']}#{i}" for i, e in enumerate(events) for u in e["urls"]
    }
    out = []
    for r in rows:
        label = labels.get(r["url"]) or {}
        if not label.get("film_id") or news[r["url"]] < cutoff:
            continue
        sp = bool(label.get("should_publish"))
        out.append(
            Story(
                url=r["url"],
                story_id=r["story_id"],
                film_id=label["film_id"],
                day=date.fromisoformat(r["day"]),
                at=datetime.fromisoformat(r.get("published_at") or r["fetched_at"]),
                text=dupe_text(r),
                should_publish=sp,
                event=event_of.get(r["url"]) if sp else None,
            )
        )
    return out


def batches(stories: Sequence[Story]) -> dict[tuple[str, date], list[Story]]:
    out: dict[tuple[str, date], list[Story]] = defaultdict(list)
    for s in stories:
        out[(s.film_id, s.day)].append(s)
    return dict(sorted(out.items()))


def run_case(
    stories: Sequence[Story], similarity: Similarity, case: Case, threshold: float
) -> list[Settled]:
    """Every story the case settles at the threshold. `event` compares a batch with the
    film's stories in true events from earlier days (the population's, as a run would have
    published them)."""
    in_events: dict[str, list[Story]] = defaultdict(list)
    for s in sorted(stories, key=lambda s: (s.at, s.story_id)):
        if s.event is not None:
            in_events[s.film_id].append(s)
    out: list[Settled] = []
    for (film, day), batch in batches(stories).items():
        earlier = [e for e in in_events[film] if e.day < day] if case == "event" else []
        _, settled = settle(
            batch,
            earlier,
            similarity,
            batch_at=threshold if case == "batch" else None,
            event_at=threshold if case == "event" else None,
        )
        out += settled
    return out


# --- Thresholds and the bar (D-3045.6) ----------------------------------------------------


def pick_threshold(
    by_threshold: Mapping[float, Sequence[Settled]], weeks: set[int]
) -> float | None:
    """The lowest threshold on the grid whose settled stories in `weeks` hold the precision
    bar; None when none does."""
    for t in sorted(by_threshold):
        p = tally(s for s in by_threshold[t] if s.story.week in weeks).precision
        if p is not None and p >= BAR_PRECISION:
            return t
    return None


def out_of_week(
    by_threshold: Mapping[float, Sequence[Settled]], weeks: Sequence[int] = range(TRAINING_WEEKS)
) -> tuple[list[dict[str, Any]], Tally]:
    """Each week scored at the threshold picked on the others, and the folds pooled. A fold
    with no threshold settles nothing."""
    folds, pooled = [], []
    for week in weeks:
        t = pick_threshold(by_threshold, set(weeks) - {week})
        mine = [s for s in by_threshold[t] if s.story.week == week] if t is not None else []
        pooled += mine
        folds.append({"week": week, "threshold": t, **tally(mine).as_dict()})
    return folds, tally(pooled)


def meets_bar(settled: int, population: int, precision: float | None) -> bool:
    return (
        population > 0
        and settled / population >= BAR_SHARE
        and precision is not None
        and precision >= BAR_PRECISION
    )


# --- Pairs --------------------------------------------------------------------------------


def candidate_pairs(stories: Sequence[Story], case: Case) -> list[tuple[Story, Story]]:
    """Every pair the case could match: two stories of one batch, or a story and an earlier
    story in one of its film's true events at most 14 days older."""
    if case == "batch":
        return [p for batch in batches(stories).values() for p in combinations(batch, 2)]
    in_events: dict[str, list[Story]] = defaultdict(list)
    for s in stories:
        if s.event is not None:
            in_events[s.film_id].append(s)
    return [
        (s, e)
        for s in stories
        for e in in_events[s.film_id]
        if e.day < s.day and (s.day - e.day).days <= EVENT_WINDOW_DAYS
    ]


def pair_scores(
    pairs: Sequence[tuple[Story, Story]], similarity: Similarity, threshold: float
) -> dict[str, Any]:
    """Precision and recall of "same true event" over every pair, at the threshold."""
    same = [a.event is not None and a.event == b.event for a, b in pairs]
    predicted = [similarity(a, b) >= threshold for a, b in pairs]
    tp = sum(1 for s, p in zip(same, predicted, strict=True) if s and p)
    return {
        "pairs": len(pairs),
        "same_event": sum(same),
        "matched": sum(predicted),
        "precision": _r(tp / sum(predicted)) if any(predicted) else None,
        "recall": _r(tp / sum(same)) if any(same) else None,
    }


# --- measure ------------------------------------------------------------------------------


def errors(settled: Sequence[Settled], limit: int = 12) -> dict[str, Any]:
    wrong = sorted((s for s in settled if verdict(s) == "wrong"), key=lambda s: -s.similarity)
    return {
        "by_kind": dict(Counter(error_kind(s) for s in wrong)),
        "examples": [
            {
                "kind": error_kind(s),
                "similarity": round(s.similarity, 3),
                "story": s.story.text[:140],
                "followed": s.followed.text[:140],
                "days_apart": (s.story.day - s.followed.day).days,
            }
            for s in wrong[:limit]
        ],
    }


def measure_one(stories: Sequence[Story], similarity: Similarity, case: Case) -> dict[str, Any]:
    n = len(stories)
    by_threshold = {t: run_case(stories, similarity, case, t) for t in GRID}
    pairs = candidate_pairs(stories, case)
    folds, pooled = out_of_week(by_threshold)
    frozen = pick_threshold(by_threshold, set(range(TRAINING_WEEKS)))
    at_frozen = by_threshold[frozen] if frozen is not None else []
    return {
        "frozen_threshold": frozen,
        "out_of_week": {
            "folds": folds,
            "pooled": pooled.as_dict(n),
            "passes": meets_bar(pooled.settled, n, pooled.precision),
        },
        "all_weeks": tally(at_frozen).as_dict(n),
        "pairs": (pair_scores(pairs, similarity, frozen) if frozen is not None else None),
        "errors": errors(at_frozen),
        "errors_out_of_week": errors(
            [
                s
                for f in folds
                if f["threshold"] is not None
                for s in by_threshold[f["threshold"]]
                if s.story.week == f["week"]
            ]
        ),
        "curve": [
            {
                "threshold": t,
                **tally(by_threshold[t]).as_dict(n),
                "wrong_by_kind": errors(by_threshold[t], limit=0)["by_kind"],
                "pairs": pair_scores(pairs, similarity, t),
            }
            for t in GRID
            if round(t * 100) % 5 == 0 and by_threshold[t]
        ],
    }


def choose(results: Mapping[str, Mapping[Case, Mapping[str, Any]]]) -> dict[str, Any]:
    """Per case, the passing measure that settles the most stories out of week, if any."""
    out: dict[str, Any] = {}
    for case in CASES:
        passing = [
            (r[case]["out_of_week"]["pooled"]["settled"], m)
            for m, r in results.items()
            if r[case]["out_of_week"]["passes"]
        ]
        if passing:
            _, m = max(passing)
            out[case] = {
                "passes": True,
                "measure": m,
                "threshold": results[m][case]["frozen_threshold"],
            }
        else:
            out[case] = {"passes": False, "measure": None, "threshold": None}
    return out


def measure(args: argparse.Namespace) -> dict[str, Any]:
    rows = read_jsonl(args.rows)
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    news = {r["url"]: r["score"] for r in read_jsonl(args.news_scores)}
    stories = population(rows, labels, read_jsonl(args.events), news, args.news_cutoff)
    measures: dict[str, Similarity] = {JACCARD: jaccard_similarity(stories)}
    for spec in args.vectors:
        name, path = spec.split("=", 1)
        measures[name] = cosine_similarity({r["url"]: r["vector"] for r in read_jsonl(Path(path))})
    results = {m: {c: measure_one(stories, sim, c) for c in CASES} for m, sim in measures.items()}
    chosen = choose(results)
    return {
        "population": {
            "stories": len(stories),
            "should_publish": sum(s.should_publish for s in stories),
            "in_true_events": len({s.event for s in stories if s.event}),
            "batches": len(batches(stories)),
            "batches_of_one": sum(1 for b in batches(stories).values() if len(b) == 1),
            "by_week": dict(sorted(Counter(s.week for s in stories).items())),
        },
        "news_cutoff": args.news_cutoff,
        "bar": {
            "share": BAR_SHARE,
            "precision": BAR_PRECISION,
            "event_window_days": EVENT_WINDOW_DAYS,
        },
        "measures": results,
        "verdict": chosen,
    }


def frozen_settings(report: Mapping[str, Any]) -> dict[str, Any] | None:
    """The settings the freeze commit holds: the passing cases' measures and thresholds, the
    cut-off and the bar. None when no case passes."""
    cases = {c: v for c, v in report["verdict"].items() if v["passes"]}
    if not cases:
        return None
    return {
        "ticket": "NEU-3045",
        "news_cutoff": report["news_cutoff"],
        "bar": report["bar"],
        "cases": {
            c: {"measure": v["measure"], "threshold": v["threshold"]} for c, v in cases.items()
        },
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="spike_dupes",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    m = sub.add_parser("measure")
    m.add_argument("--rows", type=Path, required=True)
    m.add_argument("--labels", type=Path, required=True)
    m.add_argument("--events", type=Path, required=True)
    m.add_argument("--news-scores", type=Path, required=True)
    m.add_argument("--news-cutoff", type=float, default=NEWS_CUTOFF)
    m.add_argument("--vectors", action="append", default=[], help="name=path, once per encoder")
    m.add_argument("--out", type=Path, help="the report, also printed")
    m.add_argument("--settings-out", type=Path, help="the frozen settings, if a case passes")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    report = measure(args)
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
    print(text)
    if args.settings_out:
        settings = frozen_settings(report)
        if settings is None:
            print("no case passes the bar: no settings written, the spike ends", file=sys.stderr)
        else:
            args.settings_out.write_text(json.dumps(settings, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
