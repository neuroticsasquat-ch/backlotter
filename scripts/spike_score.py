"""Score the NEU-3031 spike's exploration on the training weeks (NEU-3037, spec § *Exploration*).

No model call, no database. Run it in the container:

    task shell
    python scripts/spike_score.py replay --run replays/<name>_<from>_<to> \
        --baseline replays/today_<from>_<to> --rows spike-data/training.jsonl \
        --labels spike-data/training.labels.jsonl --events spike-data/training.events.jsonl
    python scripts/spike_score.py steps --rows spike-data/training.jsonl \
        --labels spike-data/training.labels.jsonl --spans spike-data/training.tags-gliner.jsonl \
        --news-scores spike-data/ml/news.scores.jsonl --news-cutoff 0.0123 \
        --ranks spike-data/ml/rank.ranks.jsonl --ranker-k 8

**`replay`** scores one replay against the model-labelled true events with
`compute_event_metrics` (spec § *The event score*), and prints per-story should-publish
precision and recall beside it, which judge nothing. It projects the arrangement's monthly
spend by NEU-3012's method (D-3012.9) applied stage by stage: production's 30-day cost of the
`today` pair, times the arrangement's uncached cost over `today`'s on the same window. The
Anthropic figure, cluster and summarize included, must be under $139 for the shortlist
(D-3031.13).

**`steps`** reads the pre-model steps on all four weeks with no model call: for each step, the
share of should-publish stories it keeps and of the rest it takes from the model's queue.

**`hold-out`** (NEU-3038, D-3038.11) scores every hold-out run against Tom's rulings and
applies the adoption rule (NEU-3031 spec § *The adoption rule*), writing `result.json`:

    python scripts/spike_score.py hold-out --rulings tests/fixtures/link/holdout_rulings.json \
        --runs docs/measurements/<date>-neu-3038-runs --out <dir>/result.json \
        [--reference replays/3039]

True events come from the rulings alone. A window story in any run's published events with no
ruling stops it with exit 1: an unruled story never counts silently as wrong. `--reference`
checks each run's arrangement block against the exploration run of the same name, on stderr;
it never changes `result.json`.
"""

import argparse
import gzip
import json
import sys
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from upmovies.link.metrics import PublishedEvent, TrueEvent, compute_event_metrics

# Production's 30-day cost of each stage on today's pair, from NEU-3012's projection
# (`docs/measurements/2026-12-12-neu-3012-claude-benchmark.md` § *Projection*): link on
# DeepInfra DeepSeek V4-Flash as measured; cluster on Opus 5.5 and summarize on Haiku 5.5
# without caching, as routed by NEU-3013.
PRODUCTION_MONTH = {"link": 2.43, "cluster": 15.87, "summarize": 0.07}
ANTHROPIC_HEADROOM = 139.0


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Split on newlines only: `splitlines` also breaks on U+2028, which story text holds."""
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


def in_window(row: Mapping[str, Any], start: date, end: date) -> bool:
    fetched = datetime.fromisoformat(row["fetched_at"]).astimezone(UTC).date()
    return start <= fetched < end


def true_events(events: Sequence[Mapping[str, Any]], window_urls: set[str]) -> list[TrueEvent]:
    """The labelled events, cut to the window's stories. An event with none there is not one
    of the window's."""
    out = []
    for i, e in enumerate(events):
        urls = frozenset(u for u in e["urls"] if u in window_urls)
        if urls:
            out.append(
                TrueEvent(key=f"{e['event']}#{i}", film_id=UUID(e["film_id"]), story_urls=urls)
            )
    return out


def published_events(rows: Sequence[Mapping[str, Any]]) -> list[PublishedEvent]:
    return [
        PublishedEvent(
            key=r["event_id"],
            film_id=UUID(r["film_id"]),
            created_at=datetime.fromisoformat(r["created_at"]),
            story_urls=frozenset(r["story_urls"]),
        )
        for r in rows
        if r["story_urls"]
    ]


def story_scores(
    published: Sequence[PublishedEvent], labels: Mapping[str, Mapping[str, Any]], window: set[str]
) -> dict[str, Any]:
    """Per-story should-publish precision and recall: a published story is right when it is
    labelled should-publish on the film of the event it was published in."""
    film_of = {u: str(p.film_id) for p in published for u in p.story_urls}
    should = {u for u in window if labels.get(u, {}).get("should_publish")}
    right = sum(1 for u, f in film_of.items() if u in should and labels[u]["film_id"] == f)
    p = right / len(film_of) if film_of else 0.0
    r = right / len(should) if should else 0.0
    return {
        "published_stories": len(film_of),
        "should_publish": len(should),
        "right": right,
        "precision": round(p, 4),
        "recall": round(r, 4),
    }


def projection(summary: Mapping[str, Any], baseline: Mapping[str, Any]) -> dict[str, Any]:
    """Monthly spend by stage: production's 30-day cost of `today`, times this run's uncached
    cost over `today`'s on the same window. A stage `today` does not have (the news gate) is
    scaled by the link stage's volume: it is asked about the stories link would be."""
    mine, base = summary["cost_usd_uncached"], baseline["cost_usd_uncached"]
    arrangement = summary["arrangement"]
    providers = {
        "link": arrangement["link_provider"],
        "cluster": arrangement["cluster_provider"],
        "gate": arrangement.get("gate_provider"),
        "summarize": "anthropic",
    }
    month: dict[str, float] = {}
    for stage in ("link", "cluster"):
        if base.get(stage):
            month[stage] = PRODUCTION_MONTH[stage] * mine.get(stage, 0.0) / base[stage]
    if mine.get("gate") and base.get("link"):
        month["gate"] = PRODUCTION_MONTH["link"] * mine["gate"] / base["link"]
    month["summarize"] = PRODUCTION_MONTH["summarize"]
    anthropic = sum(c for stage, c in month.items() if providers.get(stage) == "anthropic")
    return {
        "by_stage": {k: round(v, 2) for k, v in month.items()},
        "providers": {k: v for k, v in providers.items() if k in month},
        "anthropic": round(anthropic, 2),
        "affordable": anthropic < ANTHROPIC_HEADROOM,
    }


def score_replay(args: argparse.Namespace) -> dict[str, Any]:
    summary = json.loads((args.run / "summary.json").read_text())
    baseline = json.loads((args.baseline / "summary.json").read_text())
    if summary["window"] != baseline["window"]:
        raise SystemExit("the baseline replay must cover the same window")
    if summary.get("hold_out"):
        raise SystemExit("this scores the training weeks; a hold-out run is NEU-3038's")
    start = date.fromisoformat(summary["window"]["from"])
    end = date.fromisoformat(summary["window"]["to"])
    rows = [r for r in read_jsonl(args.rows) if in_window(r, start, end)]
    window = {r["url"] for r in rows}
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    truth = true_events(read_jsonl(args.events), window)
    published = published_events(read_jsonl(args.run / "events.jsonl"))
    metrics = compute_event_metrics(published, truth)
    spent = sum(summary["cost_usd"].values())
    return {
        "arrangement": summary["arrangement"]["name"],
        "window": summary["window"],
        "stories": len(window),
        "event": None
        if metrics is None
        else {
            "published": metrics.n_published,
            "right": metrics.n_right,
            "true": metrics.n_true,
            "found": metrics.n_found,
            "precision": round(metrics.precision, 4),
            "recall": round(metrics.recall, 4),
            "f1": round(metrics.f1, 4),
        },
        "story": story_scores(published, labels, window),
        "spend": {
            "spent": round(spent, 4),
            "uncached": round(sum(summary["cost_usd_uncached"].values()), 4),
            "by_stage_uncached": summary["cost_usd_uncached"],
        },
        "month": projection(summary, baseline),
        "tally": summary["tally"],
    }


def steps(args: argparse.Namespace) -> dict[str, Any]:
    rows = read_jsonl(args.rows)
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    spans = {r["url"]: r for r in read_jsonl(args.spans)}
    news = {r["url"]: r["score"] for r in read_jsonl(args.news_scores)}
    ranks = {r["url"]: r["film_ids"] for r in read_jsonl(args.ranks)}
    queue = [r for r in rows if r["candidates"] and r["rule"]["outcome"] != "reject"]

    def is_sp(r: Mapping[str, Any]) -> bool:
        return bool(labels[r["url"]]["should_publish"])

    def keeps_film(r: Mapping[str, Any], films: Sequence[str]) -> bool:
        return labels[r["url"]]["film_id"] in films

    checks: dict[str, Any] = {
        "rule": lambda r: r["rule"]["outcome"] != "reject",
        "no-span": lambda r: bool(spans[r["url"]]["spans"]),
        "news-classifier": lambda r: news[r["url"]] >= args.news_cutoff,
        "span-prune (film kept)": lambda r: keeps_film(r, spans[r["url"]]["matched_film_ids"]),
        f"ranker top-{args.ranker_k} (film kept)": lambda r: keeps_film(
            r, ranks[r["url"]][: args.ranker_k]
        ),
    }
    sp_all = [r for r in rows if r["candidates"] and is_sp(r)]
    out: dict[str, Any] = {
        "stories": len(rows),
        "rule_undecided_queue": len(queue),
        "should_publish": len(sp_all),
        "steps": {},
    }
    for name, keep in checks.items():
        pool = rows if name == "rule" else queue
        sp = [r for r in pool if r["candidates"] and is_sp(r)]
        rest = [r for r in pool if r["candidates"] and not is_sp(r)]
        out["steps"][name] = {
            "should_publish_kept": round(sum(map(keep, sp)) / len(sp), 4) if sp else None,
            "rest_taken_from_model": round(1 - sum(map(keep, rest)) / len(rest), 4)
            if rest
            else None,
        }
    span_sets = [len(spans[r["url"]]["matched_film_ids"]) for r in queue]
    out["candidates_offered_mean"] = {
        "retrieved": round(sum(len(r["candidates"]) for r in queue) / len(queue), 2),
        "span-prune": round(sum(span_sets) / len(queue), 2),
        f"ranker top-{args.ranker_k}": round(
            sum(min(len(r["candidates"]), args.ranker_k) for r in queue) / len(queue), 2
        ),
    }
    return out


# --- The identity decider and the people source (NEU-3039, D-3039.7, D-3039.9) ------------

IDENTITY_PRECISION = 0.98
IDENTITY_COVERAGE = 0.25


def labelled_film(row: Mapping[str, Any], labels: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The film a story is about: the fixture's hand label, resolved to the candidate with its
    TMDB id, else the model label's. None when it is about no candidate."""
    if "labels" in row:
        hand = row["labels"]
        if hand.get("relation") != "about":
            return None
        return next(
            (c["film_id"] for c in row["candidates"] if c.get("tmdb_id") == hand["film_tmdb_id"]),
            None,
        )
    label = labels.get(row["url"])
    return label.get("film_id") if label else None


def identity_queue(
    rows: Sequence[Mapping[str, Any]], news: Mapping[str, float], news_cutoff: float
) -> list[Mapping[str, Any]]:
    """The stories the identity call sees in `identity>cluster-news`: candidates offered, not
    rejected by the rule, and past the news classifier."""
    return [
        r
        for r in rows
        if r["candidates"]
        and r["rule"]["outcome"] != "reject"
        and news.get(r["url"], 1.0) >= news_cutoff
    ]


def decider_curve(
    queue: Sequence[Mapping[str, Any]],
    labels: Mapping[str, Mapping[str, Any]],
    top: Mapping[str, tuple[str, float]],
) -> list[tuple[float, float, float]]:
    """(cut-off, precision, coverage) at every distinct top score, highest first. A story is
    decided when its top film scores at or over the cut-off, and right when that film is the
    one it is labelled about; a story about no film is wrong."""
    scored = sorted(
        ((top[r["url"]][1], top[r["url"]][0] == labelled_film(r, labels)) for r in queue),
        key=lambda t: -t[0],
    )
    out = []
    right = 0
    for i, (score, ok) in enumerate(scored, start=1):
        right += ok
        if i == len(scored) or scored[i][0] != score:
            out.append((score, right / i, i / len(queue)))
    return out


def joint_cutoff(
    curves: Sequence[Sequence[tuple[float, float, float]]], bar: float
) -> float | None:
    """The lowest cut-off at which every curve's precision is at least `bar`, or None.

    A curve holds a point at each of its own top scores, so the curves rarely share one. A
    cut-off between two points decides the stories at or over it, which is the precision of
    the lowest point at or over it; every score on any curve is tried."""

    def precision_at(curve: Sequence[tuple[float, float, float]], cut: float) -> float | None:
        at = [p for t, p, _ in curve if t >= cut]
        return at[-1] if at else None

    for cut in sorted({t for curve in curves for t, _, _ in curve}):
        precisions = [precision_at(curve, cut) for curve in curves]
        if all(p is not None and p >= bar for p in precisions):
            return cut
    return None


def identity(args: argparse.Namespace) -> dict[str, Any]:
    """The no-model identity decider (D-3039.9): the lowest cut-off at which the ranker's top
    film is the labelled film for at least 0.98 of the stories decided, on the fixture and on
    the training weeks separately, scored out of fold; and whether it decides enough of the
    training weeks' queue to be replayed."""
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    news = {r["url"]: float(r["score"]) for r in read_jsonl(args.news_scores)}
    top = {
        r["url"]: (r["film_ids"][0], r["scores"][0])
        for r in read_jsonl(args.ranks)
        if r["film_ids"]
    }
    populations = {
        "fixture": identity_queue(read_jsonl(args.fixture), news, args.news_cutoff),
        "training": identity_queue(read_jsonl(args.rows), news, args.news_cutoff),
    }
    curves = {name: decider_curve(q, labels, top) for name, q in populations.items()}
    cut = joint_cutoff(list(curves.values()), IDENTITY_PRECISION)
    out: dict[str, Any] = {"cutoff": round(cut, 5) if cut is not None else None}
    for name, queue in populations.items():
        decided = [r for r in queue if cut is not None and top[r["url"]][1] >= cut]
        right = sum(top[r["url"]][0] == labelled_film(r, labels) for r in decided)
        out[name] = {
            "queue": len(queue),
            "decided": len(decided),
            "coverage": round(len(decided) / len(queue), 4) if queue else None,
            "precision": round(right / len(decided), 4) if decided else None,
            "curve": [
                {"cutoff": round(t, 4), "precision": round(p, 4), "coverage": round(c, 4)}
                for t, p, c in curves[name][:: max(1, len(curves[name]) // 40)]
            ],
        }
    out["replayed"] = bool(cut is not None and out["training"]["coverage"] >= IDENTITY_COVERAGE)
    return out


def pools(args: argparse.Namespace) -> dict[str, Any]:
    """The people source on its three pools (D-3039.7): the fixture's hand-labelled retrieval
    misses, the training weeks' should-publish stories whose title is not in their text, and
    the training stories labelled production news about no film, re-labelled with the
    source's films added. A **find** is a pool-3 story the re-label calls should-publish on a
    film the people source added; any other film is the labeller changing its mind."""
    fixture = read_jsonl(args.fixture)
    training = read_jsonl(args.rows)
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    offered = {r["url"]: r for p in args.people for r in read_jsonl(p)}
    no_title = {r["url"] for r in read_jsonl(args.no_title)}

    misses = [
        r
        for r in fixture
        if r["labels"]["relation"] == "about"
        and not any(c.get("tmdb_id") == r["labels"]["film_tmdb_id"] for c in r["candidates"])
    ]
    pool1 = sum(r["labels"]["film_tmdb_id"] in offered[r["url"]]["tmdb_ids"] for r in misses)
    sp_no_title = [r for r in training if r["url"] in no_title]
    pool2 = sum(labels[r["url"]]["film_id"] in offered[r["url"]]["film_ids"] for r in sp_no_title)
    news_no_film = [
        r
        for r in training
        if labels.get(r["url"], {}).get("production_news") is True
        and labels[r["url"]].get("film_id") is None
    ]
    asked = [r for r in news_no_film if offered[r["url"]]["added"]]
    relabels = {r["url"]: r for r in read_jsonl(args.relabels)} if args.relabels else {}
    finds = [
        u
        for u, lab in relabels.items()
        if lab["should_publish"] and lab["film_id"] in offered[u]["added"]
    ]
    other_film = [u for u, lab in relabels.items() if lab["should_publish"] and u not in set(finds)]
    queue = [r for r in training if r["candidates"] and r["rule"]["outcome"] != "reject"]
    return {
        "pool1_fixture_misses": {"stories": len(misses), "offered": pool1},
        "pool2_no_title_should_publish": {"stories": len(sp_no_title), "offered": pool2},
        "pool3_news_no_film": {
            "stories": len(news_no_film),
            "with_a_film_added": len(asked),
            "relabelled": len(relabels),
            "finds": len(finds),
            "find_urls": finds,
            "should_publish_on_a_retrieved_film": len(other_film),
        },
        "films_added_per_story": round(
            sum(len(offered[r["url"]]["added"]) for r in queue) / len(queue), 3
        ),
        "films_offered_per_story": round(
            sum(len(offered[r["url"]]["film_ids"]) for r in queue) / len(queue), 3
        ),
        "qualifies": len(finds) >= 4,
    }


# --- The hold-out (NEU-3038, D-3038.11) ----------------------------------------------------

RECALL_SLACK = 0.03
BASELINE = "today"


class UnruledStories(SystemExit):
    """A published story has no ruling: the score would count it wrong without anyone saying
    so (D-3038.11)."""


def ruled_true_events(stories: Sequence[Mapping[str, Any]]) -> list[TrueEvent]:
    """The true events, from the rulings alone: each film's should-publish stories, grouped by
    the event Tom ruled. A story from the random draw counts like any other."""
    events: dict[tuple[str, str], set[str]] = defaultdict(set)
    for s in stories:
        ruling = s["ruling"]
        if ruling["should_publish"]:
            events[(ruling["film_id"], ruling["event"])].add(s["url"])
    return [
        TrueEvent(key=f"{film}:{event}", film_id=UUID(film), story_urls=frozenset(urls))
        for (film, event), urls in sorted(events.items())
    ]


def unruled(runs: Mapping[str, Sequence[PublishedEvent]], ruled: set[str]) -> dict[str, int]:
    """By run, how many of its published stories have no ruling."""
    out = {}
    for name, events in runs.items():
        missing = {u for e in events for u in e.story_urls} - ruled
        if missing:
            out[name] = len(missing)
    return out


def adoption(
    today: Sequence[tuple[float, float]],
    arms: Mapping[str, Sequence[tuple[float, float]]],
    month: Mapping[str, float],
) -> dict[str, Any]:
    """The adoption rule (NEU-3031 spec § *The adoption rule*), on each run's (event F1, event
    recall). Pure.

    *Spread* is the highest minus the lowest F1 of `today`'s runs. An arrangement's lowest run
    is its run with the lowest F1 (the lower recall on a tie). It qualifies when that run's F1
    beats `today`'s mean F1 by more than the spread, and that run's recall is no more than 0.03
    below `today`'s mean recall. Among qualifiers the highest lowest-run F1 wins; of those
    within the spread of it, the lowest projected monthly cost (`month`), then the higher F1,
    then the name."""
    f1s = [f for f, _ in today]
    spread = max(f1s) - min(f1s)
    mean_f1 = sum(f1s) / len(f1s)
    mean_recall = sum(r for _, r in today) / len(today)
    report: dict[str, Any] = {}
    for name, runs in sorted(arms.items()):
        f1, recall = min(runs, key=lambda run: (run[0], run[1]))
        margin = f1 - mean_f1
        f1_test = margin > spread
        recall_test = recall >= mean_recall - RECALL_SLACK
        report[name] = {
            "lowest_f1": round(f1, 4),
            "lowest_run_recall": round(recall, 4),
            "f1_over_today": round(margin, 4),
            "f1_test": f1_test,
            "recall_under_today": round(mean_recall - recall, 4),
            "recall_test": recall_test,
            "qualifies": f1_test and recall_test,
            "month": month.get(name),
        }
    qualified = [n for n, r in report.items() if r["qualifies"]]
    adopt = None
    if qualified:
        best = max(report[n]["lowest_f1"] for n in qualified)
        close = [n for n in qualified if best - report[n]["lowest_f1"] <= spread + 1e-9]
        adopt = min(close, key=lambda n: (month.get(n, float("inf")), -report[n]["lowest_f1"], n))
    return {
        "today": {
            "mean_f1": round(mean_f1, 4),
            "mean_recall": round(mean_recall, 4),
            "spread": round(spread, 4),
        },
        "arrangements": report,
        "adopt": adopt,
    }


def opus_agreement(stories: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Opus's proposals against the rulings, over the pool. A should-publish proposal is right
    only on the ruled film. Film and news match when the films agree (both none included) and,
    where Tom ruled a film, the production-news answers agree."""
    proposed = [s for s in stories if s["opus"]["should_publish"]]
    ruled = [s for s in stories if s["ruling"]["should_publish"]]

    def same_film(s: Mapping[str, Any]) -> bool:
        return s["opus"]["film_id"] == s["ruling"]["film_id"]

    right = [s for s in proposed if s["ruling"]["should_publish"] and same_film(s)]
    both = [
        s
        for s in stories
        if same_film(s)
        and (
            s["ruling"]["film_id"] is None
            or s["opus"]["production_news"] == s["ruling"]["production_news"]
        )
    ]
    return {
        "pooled": len(stories),
        "proposed_should_publish": len(proposed),
        "ruled_should_publish": len(ruled),
        "should_publish_precision": round(len(right) / len(proposed), 4) if proposed else None,
        "should_publish_recall": round(len(right) / len(ruled), 4) if ruled else None,
        "film_and_news_match": round(len(both) / len(stories), 4) if stories else None,
    }


def read_run_events(run: Path) -> list[dict[str, Any]]:
    """A run's published events, plain or gzipped (the committed copies are gzipped)."""
    plain, packed = run / "events.jsonl", run / "events.jsonl.gz"
    text = plain.read_text() if plain.exists() else gzip.decompress(packed.read_bytes()).decode()
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def mean_costs(summaries: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    stages = {stage for s in summaries for stage in s["cost_usd_uncached"]}
    return {
        stage: sum(s["cost_usd_uncached"].get(stage, 0.0) for s in summaries) / len(summaries)
        for stage in sorted(stages)
    }


def event_score(metrics: Any) -> dict[str, Any]:
    return {
        "published": metrics.n_published,
        "right": metrics.n_right,
        "true": metrics.n_true,
        "found": metrics.n_found,
        "precision": round(metrics.precision, 4),
        "recall": round(metrics.recall, 4),
        "f1": round(metrics.f1, 4),
    }


TODAY_RUNS = 3


def hold_out(args: argparse.Namespace) -> dict[str, Any]:
    rulings = json.loads(args.rulings.read_text())
    stories = rulings["stories"]
    window = {k: rulings["window"].get(k) for k in ("from", "to")}
    truth = ruled_true_events(stories)
    if not truth:
        raise SystemExit("the rulings hold no should-publish story: the score is undefined")
    run_dirs = sorted(p for p in args.runs.iterdir() if (p / "summary.json").exists())
    summaries = {p.name: json.loads((p / "summary.json").read_text()) for p in run_dirs}
    published = {p.name: published_events(read_run_events(p)) for p in run_dirs}
    missing = unruled(published, {s["url"] for s in stories})
    if missing:
        raise UnruledStories(f"published stories with no ruling, by run: {missing}")
    runs: dict[str, Any] = {}
    exact: dict[str, tuple[float, float]] = {}
    by_arrangement: dict[str, list[str]] = defaultdict(list)
    for name in sorted(summaries):
        summary = summaries[name]
        if not summary.get("hold_out"):
            raise SystemExit(f"{name} is not a hold-out run")
        if summary["window"] != window:
            raise SystemExit(f"{name} covers {summary['window']}, not the window {window}")
        metrics = compute_event_metrics(published[name], truth)
        assert metrics is not None  # truth is not empty
        arrangement = summary["arrangement"]["name"]
        by_arrangement[arrangement].append(name)
        exact[name] = (metrics.f1, metrics.recall)
        runs[name] = {
            "arrangement": arrangement,
            "event": event_score(metrics),
            "spent": round(sum(summary["cost_usd"].values()), 4),
            "uncached": round(sum(summary["cost_usd_uncached"].values()), 4),
            "verdict_check": summary.get("verdict_check"),
        }
    if len(by_arrangement.get(BASELINE, ())) != TODAY_RUNS:
        raise SystemExit(f"the spread needs {TODAY_RUNS} {BASELINE} runs under {args.runs}")
    base = {
        "arrangement": summaries[by_arrangement[BASELINE][0]]["arrangement"],
        "cost_usd_uncached": mean_costs([summaries[n] for n in by_arrangement[BASELINE]]),
    }
    month: dict[str, Any] = {}
    for arrangement, names in sorted(by_arrangement.items()):
        mine = {
            "arrangement": summaries[names[0]]["arrangement"],
            "cost_usd_uncached": mean_costs([summaries[n] for n in names]),
        }
        projected = projection(mine, base)
        projected["total"] = round(sum(projected["by_stage"].values()), 2)
        month[arrangement] = projected

    def pairs(names: Sequence[str]) -> list[tuple[float, float]]:
        # Unrounded: the rule's strict tests must not be decided by rounding.
        return [exact[n] for n in names]

    rule = adoption(
        pairs(by_arrangement[BASELINE]),
        {a: pairs(n) for a, n in by_arrangement.items() if a != BASELINE},
        {a: m["total"] for a, m in month.items()},
    )
    random_pool = [s for s in stories if s["random"]]
    runs_spent = round(sum(r["spent"] for r in runs.values()), 4)
    spend = rulings.get("spend", {})
    return {
        "window": rulings["window"],
        "freeze_commit": rulings["freeze_commit"],
        "true_events": len(truth),
        "should_publish": sum(1 for s in stories if s["ruling"]["should_publish"]),
        "runs": runs,
        "month": month,
        "adoption": rule,
        "adopt": rule["adopt"],
        "opus": opus_agreement(stories),
        "random_draw": {
            "stories": len(random_pool),
            "should_publish": sum(1 for s in random_pool if s["ruling"]["should_publish"]),
        },
        "pool": {
            "stories": len(stories),
            "by_source": {
                source: sum(1 for s in stories if source in s["pooled_by"])
                for source in ("published", "opus", "random")
            },
        },
        "spend": {
            "runs": runs_spent,
            "labels": spend.get("labels"),
            "ticket": round(runs_spent + (spend.get("labels") or 0.0), 4),
            "spike": round(runs_spent + (spend.get("labels") or 0.0) + spend["before"], 4)
            if "before" in spend
            else None,
            "cap": spend.get("cap"),
        },
    }


def check_reference(runs: Path, reference: Path) -> list[str]:
    """Each run whose arrangement block differs from the exploration run of the same name
    (`replays/3039/<name>`, `>` written `_`)."""
    out = []
    for p in sorted(runs.iterdir()):
        if not (p / "summary.json").exists():
            continue
        arrangement = json.loads((p / "summary.json").read_text())["arrangement"]
        ref = reference / arrangement["name"].replace(">", "_") / "summary.json"
        if not ref.exists() or json.loads(ref.read_text())["arrangement"] != arrangement:
            out.append(p.name)
    return out


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    rep = sub.add_parser("replay")
    rep.add_argument("--run", type=Path, required=True)
    rep.add_argument("--baseline", type=Path, required=True, help="today's replay, same window")
    rep.add_argument("--rows", type=Path, required=True)
    rep.add_argument("--labels", type=Path, required=True)
    rep.add_argument("--events", type=Path, required=True)
    st = sub.add_parser("steps")
    st.add_argument("--rows", type=Path, required=True)
    st.add_argument("--labels", type=Path, required=True)
    st.add_argument("--spans", type=Path, required=True)
    st.add_argument("--news-scores", type=Path, required=True)
    st.add_argument("--news-cutoff", type=float, required=True)
    st.add_argument("--ranks", type=Path, required=True)
    st.add_argument("--ranker-k", type=int, required=True)
    ident = sub.add_parser("identity")
    ident.add_argument("--fixture", type=Path, required=True)
    ident.add_argument("--rows", type=Path, required=True)
    ident.add_argument("--labels", type=Path, required=True)
    ident.add_argument("--ranks", type=Path, required=True, help="out-of-fold ranker orders")
    ident.add_argument("--news-scores", type=Path, required=True)
    ident.add_argument("--news-cutoff", type=float, required=True)
    pl = sub.add_parser("pools")
    pl.add_argument("--fixture", type=Path, required=True)
    pl.add_argument("--rows", type=Path, required=True)
    pl.add_argument("--labels", type=Path, required=True)
    pl.add_argument("--people", type=Path, nargs="+", required=True, help="spike_ml people output")
    pl.add_argument("--no-title", type=Path, required=True, help="spike_ml recall --misses-out")
    pl.add_argument("--relabels", type=Path, help="pool 3's labels with the source's films")
    ho = sub.add_parser("hold-out")
    ho.add_argument("--rulings", type=Path, required=True, help="holdout_rulings.json")
    ho.add_argument("--runs", type=Path, required=True, help="a directory of hold-out runs")
    ho.add_argument("--out", type=Path, default=None, help="where to write result.json")
    ho.add_argument(
        "--reference", type=Path, default=None, help="replays/3039: check arrangement blocks"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "hold-out":
        try:
            report = hold_out(args)
        except UnruledStories as exc:
            print(f"refused: {exc.code}", file=sys.stderr)
            return 1
        text = json.dumps(report, indent=2, sort_keys=True) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text)
        print(text, end="")
        if args.reference:
            differ = check_reference(args.runs, args.reference)
            print(f"arrangement differs from {args.reference}: {differ or 'none'}", file=sys.stderr)
            return 1 if differ else 0
        return 0
    commands = {"replay": score_replay, "steps": steps, "identity": identity, "pools": pools}
    report = commands[args.command](args)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
