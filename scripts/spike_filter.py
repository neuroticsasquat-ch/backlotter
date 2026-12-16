"""Filter no-news stories ahead of the cluster call, with and without story types (NEU-3046,
`docs/specs/NEU-3046-story-type-classifier.md`).

No model call and no ML library: the filters' out-of-fold scores come from
`task ml:run -- types` (`spike_ml.story_types`). Run it in the container:

    task shell
    python scripts/spike_filter.py measure --rows spike-data/training.jsonl \
        --fixture spike-data/fixture.jsonl --labels spike-data/training.labels.3039.jsonl \
        --news-scores spike-data/ml/news.scores.jsonl --scores-dir spike-data/types/scores \
        --types spike-data/types/training.types.jsonl \
        --production-costs spike-data/types/fit.control.json --out spike-data/types/measure.json
    python scripts/spike_filter.py freeze --measure spike-data/types/measure.json \
        --model-dir spike-data/types/final/<winner> --out docs/measurements/<settings>.json
    git show HEAD:docs/measurements/<settings>.json | docker compose exec -T upmovies-backend \
        python scripts/spike_filter.py rulings --settings docs/measurements/<settings>.json \
        --committed - --model-dir spike-data/types/final/<winner> \
        --scores spike-data/types/holdout.scores.jsonl \
        --news-scores spike-data/holdout/news.scores.jsonl \
        --rulings tests/fixtures/link/holdout_rulings.json
    python scripts/spike_filter.py scores --settings docs/measurements/<settings>.json \
        --scores-dir spike-data/types/scores --news-scores spike-data/ml/news.scores.jsonl \
        --out spike-data/types/winner.replay-scores.jsonl

**`measure`** (D-3046.6, D-3046.8) reads the training weeks (2026-11-09 to 2026-12-07) and
the fixture, and refuses a row from the hold-out. For each of the 16 filters it picks the
cut-off, the highest that keeps 0.99 of should-publish stories on the training weeks and,
separately, on the fixture, the lower of the two. `after-link` counts what today's classifier
already loses against the same budget. It estimates each filter's cluster cost on `skip` from
three fixed costs over NEU-3045's population (stories at or over today's cut-off and labelled
about a film, a batch one film and one day), and names the winner. **`fit`** fits those three
costs to replays' cluster calls by least squares, a story's kind read from the call's own
reply (kept, or dropped as off-topic): on production's prompt (NEU-3056's control runs), for
the winner's estimate there, and on `skip`'s, to check D-3046.8's fixed costs.

**`freeze`** writes the frozen settings file: the winner, its cut-off, the bar and the saved
model's SHA-256. **`rulings`** (D-3046.9) checks the winner once against Tom's rulings, and
refuses a settings file that differs from the committed one, or a model whose digest differs
from the settings'. **`scores`** writes the winner's decisions as a replay score file (D-3046.10):
1 for a kept story, 0 for a rejected one, read by `replay_arrangement.py --news-scores`.
"""

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

# Today's classifier's cut-off, as `replay_arrangement.py` and the inference service use it.
NEWS_CUTOFF = 0.05117
TRAINING_START = date(2026, 11, 9)
HOLD_OUT_START = date(2026, 12, 7)
KEEP = 0.99
BAR = 0.10
TIE = 0.02
# D-3046.8's costs on `skip`: a cluster call, a story that should publish, one that should not.
SKIP_COSTS = {"call": 0.0077, "should": 0.0070, "other": 0.0037}
RULINGS_KEPT = 115
POSITIONS = ("replace", "after-link")
MODELS = ("words", "embed", "tuned", "average")
TARGETS = ("news", "type")
FILTERS = tuple(f"{p}.{m}.{t}" for p in POSITIONS for m in MODELS for t in TARGETS)
# The two reference rows: today's classifier at its own cut-off, and at the one D-3046.6 picks.
TODAY = "today"
TODAY_RAISED = "today-raised"


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Split on newlines only: `splitlines` also breaks on U+2028, which story text holds."""
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


def scores_of(path: Path) -> dict[str, float]:
    return {r["url"]: float(r["score"]) for r in read_jsonl(path)}


def simplicity(name: str) -> tuple[int, int, int]:
    """D-3046.8's order among filters within the tie: `replace` before `after-link`, then
    `words`, `embed`, `tuned`, `average`, then `news` before `type`."""
    position, model, target = name.split(".")
    return POSITIONS.index(position), MODELS.index(model), TARGETS.index(target)


# --- Cut-offs -----------------------------------------------------------------------------


def cutoff(kept_positive_scores: Iterable[float], losses: int) -> float:
    """The highest threshold under which at most `losses` of these positives score below it.
    With no loss left to spend the threshold rejects nothing."""
    pos = sorted(kept_positive_scores)
    if losses < 0 or not pos:
        return 0.0
    if losses >= len(pos):
        return math.inf
    return pos[losses]


def budget(positives: int, keep: float = KEEP) -> int:
    """How many positives a step may lose and still keep `keep` of them."""
    return math.floor((1 - keep) * positives + 1e-9)


def pick_cutoff(
    scores: Mapping[str, float],
    should: set[str],
    position: str,
    today: Mapping[str, float],
) -> float:
    """D-3046.6 on one population: `replace` may lose 1% of `should`; `after-link` the 1% less
    what today's classifier already loses, among the stories today's classifier keeps."""
    if position == "replace":
        return cutoff((scores[u] for u in should), budget(len(should)))
    kept = {u for u in should if today[u] >= NEWS_CUTOFF}
    return cutoff((scores[u] for u in kept), budget(len(should)) - (len(should) - len(kept)))


def lowest_cutoff(
    scores: Mapping[str, float],
    training: set[str],
    fixture: set[str],
    position: str,
    today: Mapping[str, float],
) -> float:
    """D-3046.6: the cut-off that keeps 0.99 on each population, the lower of the two."""
    return min(
        pick_cutoff(scores, training, position, today),
        pick_cutoff(scores, fixture, position, today),
    )


def kept_by(
    url: str, scores: Mapping[str, float], cut: float, position: str, today: Mapping[str, float]
) -> bool:
    if position == "after-link" and today[url] < NEWS_CUTOFF:
        return False
    return scores[url] >= cut


# --- The cost estimate --------------------------------------------------------------------


@dataclass(frozen=True)
class Story:
    url: str
    film_id: str | None
    day: str
    week: int
    should: bool
    headline: str


def batch_cost(stories: Iterable[Story], costs: Mapping[str, float]) -> tuple[float, int]:
    """The cluster cost of these stories, batched by film and day, and the number of calls."""
    stories = list(stories)
    calls = len({(s.film_id, s.day) for s in stories})
    total = costs["call"] * calls
    total += sum(costs["should"] if s.should else costs["other"] for s in stories)
    return total, calls


def estimate(
    stories: Sequence[Story],
    keep: set[str],
    today: Mapping[str, float],
    costs: Mapping[str, float] = SKIP_COSTS,
) -> dict[str, Any]:
    """A filter's estimated cluster cost against today's classifier's. The base population is
    every story with a labelled film that today's classifier keeps; the filter's is every
    story with a labelled film it keeps, so a story `replace` lets back in costs too."""
    about = [s for s in stories if s.film_id]
    base = [s for s in about if today[s.url] >= NEWS_CUTOFF]
    mine = [s for s in about if s.url in keep]
    base_cost, base_calls = batch_cost(base, costs)
    cost, calls = batch_cost(mine, costs)
    base_urls, mine_urls = {s.url for s in base}, {s.url for s in mine}
    no_news = [s for s in base if not s.should]
    return {
        "base_cost": base_cost,
        "cost": cost,
        "saving": 1 - cost / base_cost if base_cost else 0.0,
        "base_stories": len(base),
        "stories_removed": len(base_urls - mine_urls),
        "stories_added": len(mine_urls - base_urls),
        "base_calls": base_calls,
        "calls": calls,
        "no_news_in_base": len(no_news),
        "no_news_rejected": sum(s.url not in mine_urls for s in no_news),
    }


# --- Measuring every filter ---------------------------------------------------------------


def training_stories(
    rows: Sequence[Mapping[str, Any]], labels: Mapping[str, Mapping[str, Any]]
) -> list[Story]:
    late = [r["url"] for r in rows if date.fromisoformat(r["day"]) >= HOLD_OUT_START]
    if late:
        raise SystemExit(f"{len(late)} rows are from the hold-out, which measure never reads")
    out = []
    for r in rows:
        label = labels.get(r["url"]) or {}
        day = date.fromisoformat(r["day"])
        out.append(
            Story(
                url=r["url"],
                film_id=label.get("film_id"),
                day=r["day"],
                week=(day - TRAINING_START).days // 7,
                should=bool(label.get("should_publish")),
                headline=r["title"],
            )
        )
    return out


def measure_filter(
    name: str,
    scores: Mapping[str, float],
    stories: Sequence[Story],
    fixture_should: set[str],
    today: Mapping[str, float],
    costs: Mapping[str, float] = SKIP_COSTS,
    fixed: float | None = None,
) -> dict[str, Any]:
    """One filter's figures. `fixed` reads it at that cut-off instead of picking one."""
    position = "replace" if name in (TODAY, TODAY_RAISED) else name.split(".")[0]
    unscored = [s.url for s in stories if s.url not in scores] + [
        u for u in fixture_should if u not in scores
    ]
    if unscored:
        raise SystemExit(f"{name}: {len(unscored)} stories have no score")
    should = {s.url for s in stories if s.should}
    cut = (
        fixed
        if fixed is not None
        else lowest_cutoff(scores, should, fixture_should, position, today)
    )
    keep = {s.url for s in stories if kept_by(s.url, scores, cut, position, today)}

    def kept_share(urls: set[str]) -> float:
        return sum(kept_by(u, scores, cut, position, today) for u in urls) / len(urls)

    return {
        "cutoff": cut,
        "kept_training": kept_share(should),
        "kept_fixture": kept_share(fixture_should),
        "lost_training": sum(not kept_by(u, scores, cut, position, today) for u in should),
        "kept_out_of_week": out_of_week(scores, stories, position, today),
        **estimate(stories, keep, today, costs),
    }


def out_of_week(
    scores: Mapping[str, float], stories: Sequence[Story], position: str, today: Mapping[str, float]
) -> dict[str, Any]:
    """The cut-off picked on three training weeks and read on the fourth, for each week; the
    pooled share is every week's kept should-publish stories over all of them."""
    weeks = sorted({s.week for s in stories})
    kept = total = 0
    by_week = {}
    for week in weeks:
        rest = {s.url for s in stories if s.should and s.week != week}
        held = [s.url for s in stories if s.should and s.week == week]
        cut = pick_cutoff(scores, rest, position, today)
        k = sum(kept_by(u, scores, cut, position, today) for u in held)
        by_week[week] = round(k / len(held), 4) if held else None
        kept += k
        total += len(held)
    return {"pooled": kept / total if total else None, "by_week": by_week}


def choose(results: Mapping[str, Mapping[str, Any]]) -> str | None:
    """D-3046.8's winner: of the filters whose saving is at least the bar, the simplest within
    2 points of the best. None when no filter passes."""
    passing = {n: r for n, r in results.items() if n in FILTERS and r["saving"] >= BAR}
    if not passing:
        return None
    best = max(r["saving"] for r in passing.values())
    close = [n for n, r in passing.items() if best - r["saving"] <= TIE + 1e-12]
    return min(close, key=simplicity)


def losses(
    name: str,
    result: Mapping[str, Any],
    scores: Mapping[str, float],
    stories: Sequence[Story],
    today: Mapping[str, float],
    types: Mapping[str, str],
    headlines: int = 6,
) -> dict[str, Any]:
    """Every should-publish training story the pipeline with this filter rejects, by Haiku's
    type, with a few headlines; and how many of them today's classifier rejects too."""
    position = name.split(".")[0]
    lost = [
        s
        for s in stories
        if s.should and not kept_by(s.url, scores, result["cutoff"], position, today)
    ]
    return {
        "count": len(lost),
        "also_lost_by_today": sum(today[s.url] < NEWS_CUTOFF for s in lost),
        "by_type": dict(Counter(types.get(s.url, "none") for s in lost).most_common()),
        "headlines": [f"[{types.get(s.url, 'none')}] {s.headline}" for s in lost[:headlines]],
    }


def _round(result: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in result.items():
        if isinstance(v, float):
            out[k] = round(v, 6 if k == "cutoff" else 4)
        elif isinstance(v, dict) and k == "kept_out_of_week":
            out[k] = {**v, "pooled": None if v["pooled"] is None else round(v["pooled"], 4)}
        else:
            out[k] = v
    return out


def measure(args: argparse.Namespace) -> dict[str, Any]:
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    stories = training_stories(read_jsonl(args.rows), labels)
    fixture = read_jsonl(args.fixture)
    fixture_should = {r["url"] for r in fixture if r["labels"]["should_publish"]}
    today = scores_of(args.news_scores)
    results: dict[str, dict[str, Any]] = {
        TODAY: measure_filter(TODAY, today, stories, fixture_should, today, fixed=NEWS_CUTOFF),
        TODAY_RAISED: measure_filter(TODAY_RAISED, today, stories, fixture_should, today),
    }
    missing = []
    for name in FILTERS:
        path = args.scores_dir / f"{name}.jsonl"
        if not path.exists():
            missing.append(name)
            continue
        results[name] = measure_filter(name, scores_of(path), stories, fixture_should, today)
    winner = choose(results)
    types = {r["url"]: r["type"] for r in read_jsonl(args.types)} if args.types else {}
    out: dict[str, Any] = {
        "population": {
            "training_should_publish": sum(s.should for s in stories),
            "fixture_should_publish": len(fixture_should),
            "today_lost_training": sum(s.should and today[s.url] < NEWS_CUTOFF for s in stories),
        },
        "costs": SKIP_COSTS,
        "bar": BAR,
        "tie": TIE,
        "missing": missing,
        "filters": {n: _round(r) for n, r in results.items()},
        "passing": sorted(n for n, r in results.items() if n in FILTERS and r["saving"] >= BAR),
        "winner": winner,
    }
    if winner is not None:
        scores = scores_of(args.scores_dir / f"{winner}.jsonl")
        out["losses"] = losses(winner, results[winner], scores, stories, today, types)
        if args.production_costs:
            costs = json.loads(args.production_costs.read_text())["costs"]
            position = winner.split(".")[0]
            keep = {
                s.url
                for s in stories
                if kept_by(s.url, scores, results[winner]["cutoff"], position, today)
            }
            production = estimate(stories, keep, today, costs)
            out["production_prompt"] = {
                "costs": costs,
                "saving": round(production["saving"], 4),
            }
    return out


# --- The three costs, fitted --------------------------------------------------------------


def least_squares(x: Sequence[Sequence[float]], y: Sequence[float]) -> list[float]:
    """Ordinary least squares for three coefficients, by the normal equations."""
    a = [[sum(r[i] * r[j] for r in x) for j in range(3)] for i in range(3)]
    b = [sum(r[i] * v for r, v in zip(x, y, strict=True)) for i in range(3)]
    det = _det3(a)
    out = []
    for k in range(3):
        m = [row[:] for row in a]
        for i in range(3):
            m[i][k] = b[i]
        out.append(_det3(m) / det)
    return out


def _det3(m: Sequence[Sequence[float]]) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def reply_split(text: str) -> tuple[int, int] | None:
    """A cluster reply's stories it kept and those it put in an `off_topic` group, or None for
    a reply that does not parse."""
    try:
        reply = json.loads(text[text.index("{") :])
    except (ValueError, json.JSONDecodeError):
        return None
    kept: set[int] = set()
    dropped: set[int] = set()
    for event in reply.get("events") or []:
        (dropped if event.get("type") == "off_topic" else kept).update(event.get("stories") or [])
    return len(kept - dropped), len(dropped)


def fit(args: argparse.Namespace) -> dict[str, Any]:
    """Each cluster call's cost against its stories, split by the call's own reply: those it
    kept and those it dropped as off-topic. The reply's split stands in for the labels', which
    the replay does not keep per call (the two agree on the saved week, spec § *Known
    approximations*)."""
    x: list[list[float]] = []
    y: list[float] = []
    unparsed = 0
    for run in args.runs:
        for reply in read_jsonl(run / "replies.jsonl"):
            if reply["stage"] != "cluster":
                continue
            split = reply_split(reply["text"])
            if split is None or not sum(split):
                unparsed += 1
                continue
            x.append([1.0, float(split[0]), float(split[1])])
            y.append(float(reply["cost_usd"]))
    call, should, other = least_squares(x, y)
    return {
        "runs": [str(r) for r in args.runs],
        "calls": len(y),
        "calls_unparsed": unparsed,
        "costs": {"call": round(call, 4), "should": round(should, 4), "other": round(other, 4)},
    }


# --- Freezing, the rulings and the replay's score file ------------------------------------


def model_digest(directory: Path) -> str:
    """SHA-256 over every file under a saved model's directory: each file's path relative to
    it, a NUL, and its bytes, in path order."""
    h = hashlib.sha256()
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        h.update(str(path.relative_to(directory)).encode() + b"\0")
        h.update(path.read_bytes())
    return h.hexdigest()


def freeze(args: argparse.Namespace) -> dict[str, Any]:
    report = json.loads(args.measure.read_text())
    winner = report["winner"]
    if winner is None:
        raise SystemExit("no filter passed the bar: there is nothing to freeze")
    if args.model_dir.name != winner:
        raise SystemExit(f"{args.model_dir} is not the winner's saved model ({winner})")
    result = report["filters"][winner]
    position, model, target = winner.split(".")
    return {
        "ticket": "NEU-3046",
        "winner": winner,
        "position": position,
        "model": model,
        "target": target,
        "cutoff": result["cutoff"],
        "news_cutoff": NEWS_CUTOFF,
        "bar": BAR,
        "saving": result["saving"],
        "rulings_kept": RULINGS_KEPT,
        "model_sha256": model_digest(args.model_dir),
    }


def rulings(args: argparse.Namespace, committed: bytes) -> dict[str, Any]:
    """D-3046.9: the winner's kept count of the ruled should-publish stories, and how many
    ruled no-news stories it rejects of those today's classifier keeps."""
    if args.settings.read_bytes() != committed:
        raise SystemExit("the settings file differs from the committed one: commit it first")
    settings = json.loads(committed)
    if model_digest(args.model_dir) != settings["model_sha256"]:
        raise SystemExit("the saved model's digest differs from the frozen one")
    scores = scores_of(args.scores)
    today = scores_of(args.news_scores)
    stories = json.loads(args.rulings.read_text())["stories"]
    missing = [s["url"] for s in stories if s["url"] not in scores or s["url"] not in today]
    if missing:
        raise SystemExit(f"{len(missing)} ruled stories have no score")
    cut, position = settings["cutoff"], settings["position"]
    should = [s["url"] for s in stories if s["ruling"]["should_publish"]]
    no_news = [
        s["url"]
        for s in stories
        if not s["ruling"]["should_publish"]
        and s["ruling"]["film_id"]
        and today[s["url"]] >= NEWS_CUTOFF
    ]
    kept = sum(kept_by(u, scores, cut, position, today) for u in should)
    return {
        "winner": settings["winner"],
        "ruled": len(stories),
        "should_publish": len(should),
        "kept": kept,
        "today_kept": sum(today[u] >= NEWS_CUTOFF for u in should),
        "bar": settings["rulings_kept"],
        "passes": kept >= settings["rulings_kept"],
        "no_news_passing_today": len(no_news),
        "no_news_rejected": sum(not kept_by(u, scores, cut, position, today) for u in no_news),
    }


def replay_scores(
    scores: Mapping[str, float], today: Mapping[str, float], cut: float, position: str
) -> list[dict[str, Any]]:
    """The winner's decisions as a score file `--news-scores` reads: 1 for a story kept by
    every step before the link call, or after it for `after-link`; 0 for one rejected. A story
    the filter has no score for keeps today's classifier's decision."""
    out = []
    for url, t in today.items():
        kept = kept_by(url, scores, cut, position, today) if url in scores else t >= NEWS_CUTOFF
        out.append({"url": url, "score": 1.0 if kept else 0.0})
    return out


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    m = sub.add_parser("measure")
    m.add_argument("--rows", type=Path, required=True, help="the training weeks")
    m.add_argument("--fixture", type=Path, required=True)
    m.add_argument("--labels", type=Path, required=True, help="the training weeks' labels")
    m.add_argument("--news-scores", type=Path, required=True, help="today's, out of fold")
    m.add_argument("--scores-dir", type=Path, required=True, help="the filters' score files")
    m.add_argument("--types", type=Path, help="Haiku's types, for the winner's losses")
    m.add_argument("--production-costs", type=Path, help="`fit` on production's prompt")
    m.add_argument("--out", type=Path, required=True)
    f = sub.add_parser("fit")
    f.add_argument("--runs", type=Path, nargs="+", required=True, help="replay run directories")
    f.add_argument("--out", type=Path, required=True)
    z = sub.add_parser("freeze")
    z.add_argument("--measure", type=Path, required=True)
    z.add_argument("--model-dir", type=Path, required=True)
    z.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("rulings")
    r.add_argument("--settings", type=Path, required=True)
    r.add_argument("--committed", required=True, help="the committed copy, or - for stdin")
    r.add_argument("--model-dir", type=Path, required=True)
    r.add_argument("--scores", type=Path, required=True, help="the winner's on the ruled stories")
    r.add_argument("--news-scores", type=Path, required=True, help="today's on them")
    r.add_argument("--rulings", type=Path, required=True)
    s = sub.add_parser("scores")
    s.add_argument("--settings", type=Path, required=True)
    s.add_argument("--scores-dir", type=Path, required=True)
    s.add_argument("--news-scores", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    return parser.parse_args(argv)


def _write(path: Path, report: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "measure":
        _write(args.out, measure(args))
    elif args.command == "fit":
        _write(args.out, fit(args))
    elif args.command == "freeze":
        _write(args.out, freeze(args))
    elif args.command == "rulings":
        committed = (
            sys.stdin.buffer.read() if args.committed == "-" else Path(args.committed).read_bytes()
        )
        print(json.dumps(rulings(args, committed), indent=2))
    else:
        settings = json.loads(args.settings.read_text())
        scores = scores_of(args.scores_dir / f"{settings['winner']}.jsonl")
        today = scores_of(args.news_scores)
        lines = replay_scores(scores, today, settings["cutoff"], settings["position"])
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text("".join(json.dumps(line) + "\n" for line in lines))
        print(f"wrote {len(lines)} scores, {sum(not x['score'] for x in lines)} rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
