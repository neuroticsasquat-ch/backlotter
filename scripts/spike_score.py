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

**`extraction`** (NEU-3056, spec D-3056.6, D-3056.7) scores the cheaper-extraction arms: three
runs each of control (`identity>cluster-news`), `skip` and `split` in one directory, against the
same labels and events as `replay`:

    python scripts/spike_score.py extraction --runs docs/measurements/<date>-neu-3056-runs \
        --rows spike-data/training.jsonl --labels spike-data/training.labels.3039.jsonl \
        --events spike-data/training.events.3039.jsonl

It prints control's cluster cost by part, each run's event score and cost, the four name scores
of D-3056.6 with control's floor, the three averages of D-3056.7, and each arm's verdict. An arm
that passes goes on to the casting test (D-3056.8), which this does not run.

**`filter`** (NEU-3046, `docs/specs/NEU-3046-story-type-classifier.md` D-3046.10, D-3046.11)
scores the two replays of `identity>cluster-news-skip`, without the no-news filter and with it,
and applies the ship rule: event precision, recall and F1, true events found, stories and
cluster calls removed, uncached cluster cost and projected month:

    python scripts/spike_score.py filter --without replays/3046/without --with replays/3046/with \
        --rows spike-data/training.jsonl --labels spike-data/training.labels.3039.jsonl \
        --events spike-data/training.events.3039.jsonl

**`cadence`** (NEU-3040, `docs/specs/NEU-3040-hourly-link-cadence.md` § *What is reported*)
scores one cadence's replay beside `daily`'s over the same window: event precision, recall and
F1 pooled and by week, projected monthly cost by stage, cluster calls, fetch-to-publish
latency, late films, the share of events that gain a story after their creating step, and the
switch rule's tests (D-3040.3). **`cadence-rule`** reads the `cadence` reports and names the
cadence to switch to, or none:

    python scripts/spike_score.py cadence --run replays/3040/<run> --daily replays/3040/<daily> \
        --rows spike-data/training.jsonl --labels spike-data/training.labels.3039.jsonl \
        --events spike-data/training.events.3039.jsonl --out replays/3040/<run>.cadence.json
    python scripts/spike_score.py cadence-rule --reports replays/3040/*.cadence.json
"""

import argparse
import gzip
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from upmovies.link.metrics import PublishedEvent, TrueEvent, compute_event_metrics
from upmovies.news.subject_key import normalize_name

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


def read_run_events(run: Path, name: str = "events.jsonl") -> list[dict[str, Any]]:
    """A run's published events (or another of its JSONL files), plain or gzipped (the
    committed copies are gzipped)."""
    plain, packed = run / name, run / f"{name}.gz"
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


# --- Cheaper extraction (NEU-3056, spec D-3056.6, D-3056.7) ---------------------------------

CONTROL = "identity>cluster-news"
EXTRACTION_ARMS = {"skip": f"{CONTROL}-skip", "split": f"{CONTROL}-split"}
EXTRACTION_REPS = 3
NAME_SCORES = ("people", "organisations", "casting", "joining")
NAMES_SLACK = 0.05
EVENTS_LOST = 1
F1_SLACK = 0.015
COST_SAVING = 0.10
# Production's projected month (`2026-12-14-neu-3038-end-to-end.md`): the cluster call, and
# everything else (D-3056's *What is reported*).
CLUSTER_MONTH = 15.25
OTHER_MONTH = 0.18
ORG_BEATS = frozenset(
    {"company_attached", "company_removed", "collection_attached", "collection_removed"}
)


def read_run_rows(run: Path, name: str) -> list[dict[str, Any]]:
    """A run's `<name>.jsonl`, plain or gzipped (the committed copies are gzipped)."""
    plain, packed = run / f"{name}.jsonl", run / f"{name}.jsonl.gz"
    text = plain.read_text() if plain.exists() else gzip.decompress(packed.read_bytes()).decode()
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def clustered_on(events: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Each window story a run clustered, and the film it clustered it on."""
    return {u: e["film_id"] for e in events for u in e["story_urls"]}


def name_sets(mentions: Sequence[Mapping[str, Any]], urls: set[str]) -> dict[str, set[tuple]]:
    """The four sets D-3056.6 scores, over the stories in `urls`: people named, as (story,
    normalised name); organisations, as (story, kind, normalised name); people tied to a
    `casting` beat; people marked `joining: true`."""
    out: dict[str, set[tuple]] = {name: set() for name in NAME_SCORES}
    for m in mentions:
        if m["url"] not in urls:
            continue
        name = normalize_name(m["name_as_written"])
        if not name:
            continue
        if m["kind"] == "person":
            out["people"].add((m["url"], name))
            if m.get("event_type") == "casting":
                out["casting"].add((m["url"], name))
            if m.get("joining") is True:
                out["joining"].add((m["url"], name))
        else:
            out["organisations"].add((m["url"], m["kind"], name))
    return out


def set_f1(a: set[tuple], b: set[tuple]) -> float:
    """F1 of one set against the other, symmetric. Two empty sets agree: 1.0."""
    if not a and not b:
        return 1.0
    return 2 * len(a & b) / (len(a) + len(b))


@dataclass(frozen=True)
class ExtractionRun:
    """What one run stored: the film it clustered each story on, and its names."""

    name: str
    clustered: Mapping[str, str]
    mentions: Sequence[Mapping[str, Any]]


def common_stories(a: ExtractionRun, b: ExtractionRun) -> set[str]:
    """Stories both runs clustered on the same film: the only ones whose names compare."""
    return {u for u, film in a.clustered.items() if b.clustered.get(u) == film}


def pair_scores(a: ExtractionRun, b: ExtractionRun) -> dict[str, float]:
    urls = common_stories(a, b)
    sa, sb = name_sets(a.mentions, urls), name_sets(b.mentions, urls)
    return {name: set_f1(sa[name], sb[name]) for name in NAME_SCORES}


def mean_scores(pairs: Sequence[Mapping[str, float]]) -> dict[str, float]:
    return {name: sum(p[name] for p in pairs) / len(pairs) for name in NAME_SCORES}


def names_floor(control: Sequence[ExtractionRun]) -> dict[str, float]:
    """How well control agrees with itself: the average over its pairs of runs."""
    pairs = [pair_scores(a, b) for i, a in enumerate(control) for b in control[i + 1 :]]
    return mean_scores(pairs)


def arm_names(arm: Sequence[ExtractionRun], control: Sequence[ExtractionRun]) -> dict[str, float]:
    """An arm's agreement with control: the average over every (arm run, control run) pair."""
    return mean_scores([pair_scores(a, c) for a in arm for c in control])


def names_bar(floor: Mapping[str, float], scores: Mapping[str, float]) -> dict[str, Any]:
    """D-3056.6: each score at most 0.05 under the floor. Decided unrounded."""
    each = {name: scores[name] >= floor[name] - NAMES_SLACK for name in NAME_SCORES}
    return {"each": each, "passes": all(each.values())}


def ship_rule(control: Mapping[str, float], arm: Mapping[str, float]) -> dict[str, Any]:
    """D-3056.7 on averages: at most one fewer true event found, event F1 at most 0.015 lower,
    and an uncached cluster cost at least 10% lower. Decided unrounded."""
    found = arm["found"] >= control["found"] - EVENTS_LOST
    f1 = arm["f1"] >= control["f1"] - F1_SLACK
    cost = arm["cost"] <= control["cost"] * (1 - COST_SAVING)
    return {"found": found, "f1": f1, "cost": cost, "passes": found and f1 and cost}


def field_agreement(a: ExtractionRun, b: ExtractionRun) -> dict[str, float | None]:
    """Reported, not judged (D-3056.6): over people both runs name on a common story, the share
    whose role, department and other title agree, case aside."""
    urls = common_stories(a, b)

    def people(run: ExtractionRun) -> dict[tuple[str, str], Mapping[str, Any]]:
        out: dict[tuple[str, str], Mapping[str, Any]] = {}
        for m in run.mentions:
            if m["kind"] == "person" and m["url"] in urls:
                out.setdefault((m["url"], normalize_name(m["name_as_written"])), m)
        return out

    pa, pb = people(a), people(b)
    both = sorted(set(pa) & set(pb))

    def same(x: object, y: object) -> bool:
        fx = x.casefold().strip() if isinstance(x, str) else x
        fy = y.casefold().strip() if isinstance(y, str) else y
        return fx == fy

    return {
        f: (sum(same(pa[k].get(f), pb[k].get(f)) for k in both) / len(both) if both else None)
        for f in ("role", "department", "title_mentioned")
    }


def span_rate(run: ExtractionRun) -> float | None:
    """Reported, not judged: the share of stored names whose evidence span is in the story."""
    checked = [
        m["evidence_in_story"] for m in run.mentions if m.get("evidence_in_story") is not None
    ]
    return sum(checked) / len(checked) if checked else None


def org_beat_differences(
    arm: Sequence[ExtractionRun], control: Sequence[ExtractionRun]
) -> list[dict[str, Any]]:
    """Every organisation tied to an attach or remove beat in any run on which the arm and
    control differ (D-3056.6: too few to score). A story counts only where every run clustered
    it on the same film; an organisation a run does not name reads as no beat."""
    runs = [*control, *arm]
    films = [r.clustered for r in runs]
    urls = {u for u, f in films[0].items() if all(c.get(u) == f for c in films[1:])}

    def beats(run: ExtractionRun) -> dict[tuple[str, str, str], str | None]:
        out: dict[tuple[str, str, str], str | None] = {}
        for m in run.mentions:
            if m["kind"] != "person" and m["url"] in urls:
                out.setdefault(
                    (m["url"], m["kind"], normalize_name(m["name_as_written"])), m.get("event_type")
                )
        return out

    per_run = [beats(r) for r in runs]
    keys = {k for b in per_run for k, t in b.items() if t in ORG_BEATS}
    out = []
    for key in sorted(keys):
        c = [b.get(key) for b in per_run[: len(control)]]
        a = [b.get(key) for b in per_run[len(control) :]]
        if sorted(map(str, c)) != sorted(map(str, a)):
            out.append({"url": key[0], "kind": key[1], "name": key[2], "control": c, "arm": a})
    return out


def cluster_cost(summary: Mapping[str, Any]) -> float:
    """A run's uncached cluster cost with both of `split`'s calls counted, unrounded where the
    replay wrote it so (D-3056.7 is decided on unrounded figures)."""
    costs = summary.get("cost_usd_uncached_exact") or summary["cost_usd_uncached"]
    return costs.get("cluster", 0.0) + costs.get("extract", 0.0)


def cost_split(summaries: Sequence[Mapping[str, Any]], stage: str = "cluster") -> dict[str, Any]:
    """The cluster stage's cost by part, summed over runs, with each part's share."""
    totals: dict[str, float] = defaultdict(float)
    for s in summaries:
        for part, cost in s.get("cost_parts_uncached", {}).get(stage, {}).items():
            totals[part] += cost
    whole = sum(totals.values())
    return {
        part: {"usd": round(cost, 4), "share": round(cost / whole, 4) if whole else None}
        for part, cost in sorted(totals.items())
        if cost
    }


def extraction_run_report(
    summary: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    truth: Sequence[TrueEvent],
    labels: Mapping[str, Mapping[str, Any]],
    window: set[str],
) -> dict[str, Any]:
    published = published_events(events)
    metrics = compute_event_metrics(published, truth)
    assert metrics is not None  # truth is not empty
    tally = summary["tally"]
    calls = summary.get("calls", {})
    cached = summary.get("cached_calls", {})
    return {
        "rep": summary.get("rep"),
        "event": event_score(metrics),
        "f1_exact": metrics.f1,
        "story": story_scores(published, labels, window),
        "stories_kept": len(clustered_on(events)),
        "stories_dropped": summary.get("cluster_rejections", {}),
        "calls": {
            stage: calls.get(stage, 0) + cached.get(stage, 0) for stage in ("cluster", "extract")
        },
        # Every film whose cluster step raised: a parse failure or a failed call.
        "films_failed": tally.get("cluster_films_failed", 0),
        "extract_parse_failed": tally.get("extract_parse_failed", 0),
        "extract_skipped_no_kept": tally.get("extract_skipped_no_kept", 0),
        "cost_uncached": {
            stage: summary["cost_usd_uncached"].get(stage, 0.0) for stage in ("cluster", "extract")
        },
        "cluster_cost_exact": cluster_cost(summary),
        "thinking_tokens": summary.get("thinking_tokens", {}),
        "thinking_unknown_calls": summary.get("thinking_unknown_calls", {}),
    }


def extraction(args: argparse.Namespace) -> dict[str, Any]:
    run_dirs = sorted(p for p in args.runs.iterdir() if (p / "summary.json").exists())
    by_name: dict[str, list[Path]] = defaultdict(list)
    summaries = {p: json.loads((p / "summary.json").read_text()) for p in run_dirs}
    for p, summary in summaries.items():
        if summary.get("hold_out"):
            raise SystemExit(f"{p.name} is a hold-out run: this scores the training week")
        by_name[summary["arrangement"]["name"]].append(p)
    wanted = [CONTROL, *EXTRACTION_ARMS.values()]
    for name in wanted:
        if len(by_name.get(name, ())) != EXTRACTION_REPS:
            raise SystemExit(f"{EXTRACTION_REPS} runs of {name} are needed under {args.runs}")
    windows = {json.dumps(s["window"], sort_keys=True) for s in summaries.values()}
    if len(windows) != 1:
        raise SystemExit("every run must cover the same window")
    window = summaries[run_dirs[0]]["window"]
    start, end = date.fromisoformat(window["from"]), date.fromisoformat(window["to"])
    rows = [r for r in read_jsonl(args.rows) if in_window(r, start, end)]
    window_urls = {r["url"] for r in rows}
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    truth = true_events(read_jsonl(args.events), window_urls)
    if not truth:
        raise SystemExit("no true event in the window")

    reports: dict[str, list[dict[str, Any]]] = {}
    runs: dict[str, list[ExtractionRun]] = {}
    for name in wanted:
        paths = sorted(by_name[name], key=lambda p: (summaries[p].get("rep") or 0, p.name))
        reports[name], runs[name] = [], []
        for p in paths:
            events = read_run_rows(p, "events")
            reports[name].append(
                {
                    "run": p.name,
                    **extraction_run_report(summaries[p], events, truth, labels, window_urls),
                }
            )
            runs[name].append(
                ExtractionRun(p.name, clustered_on(events), read_run_rows(p, "mentions"))
            )

    def averages(name: str) -> dict[str, float]:
        rs = reports[name]
        return {
            "found": sum(r["event"]["found"] for r in rs) / len(rs),
            "f1": sum(r["f1_exact"] for r in rs) / len(rs),
            "precision": sum(r["event"]["precision"] for r in rs) / len(rs),
            "recall": sum(r["event"]["recall"] for r in rs) / len(rs),
            "cost": sum(r["cluster_cost_exact"] for r in rs) / len(rs),
        }

    control = averages(CONTROL)
    floor = names_floor(runs[CONTROL])
    arms_out: dict[str, Any] = {}
    for arm, name in EXTRACTION_ARMS.items():
        mine = averages(name)
        scores = arm_names(runs[name], runs[CONTROL])
        bar = names_bar(floor, scores)
        rule = ship_rule(control, mine)
        arms_out[arm] = {
            "averages": {k: round(v, 4) for k, v in mine.items()},
            "names": {k: round(v, 4) for k, v in scores.items()},
            "names_bar": bar,
            "ship_rule": rule,
            "verdict": "casting test" if bar["passes"] and rule["passes"] else "no",
            "saving": round(1 - mine["cost"] / control["cost"], 4) if control["cost"] else None,
            "month": round(CLUSTER_MONTH * mine["cost"] / control["cost"] + OTHER_MONTH, 2)
            if control["cost"]
            else None,
            "field_agreement": [field_agreement(a, c) for a in runs[name] for c in runs[CONTROL]],
            "evidence_in_story": [span_rate(r) for r in runs[name]],
            "org_beat_differences": org_beat_differences(runs[name], runs[CONTROL]),
            "thinking_cluster_mean": _mean_thinking(reports[name]),
        }
    for report in reports.values():
        for r in report:
            r.pop("f1_exact")
            r["cluster_cost_exact"] = round(r["cluster_cost_exact"], 4)
    return {
        "window": window,
        "true_events": len(truth),
        "cost_split": cost_split([summaries[p] for p in by_name[CONTROL]]),
        "runs": reports,
        "control": {
            "averages": {k: round(v, 4) for k, v in control.items()},
            "names_floor": {k: round(v, 4) for k, v in floor.items()},
            "field_agreement": [
                field_agreement(a, b)
                for i, a in enumerate(runs[CONTROL])
                for b in runs[CONTROL][i + 1 :]
            ],
            "evidence_in_story": [span_rate(r) for r in runs[CONTROL]],
            "thinking_cluster_mean": _mean_thinking(reports[CONTROL]),
            "month": round(CLUSTER_MONTH + OTHER_MONTH, 2),
        },
        "arms": arms_out,
    }


def _mean_thinking(reports: Sequence[Mapping[str, Any]]) -> float | None:
    """The cluster call's mean thinking tokens per run, None if any reply's count is unknown."""
    if any(r["thinking_unknown_calls"].get("cluster") for r in reports):
        return None
    return sum(r["thinking_tokens"].get("cluster", 0) for r in reports) / len(reports)


# --- The link cadence (NEU-3040, spec D-3040.3, § *What is reported*) ---------------------

# `identity>cluster-news`'s monthly projection by stage, $15.43 in all
# (`docs/measurements/2026-12-14-neu-3038-end-to-end.md`). A cadence's figure is this times
# its uncached cost over `daily`'s on the same window; summarize scales with events created.
ARRANGEMENT_MONTH = {"link": 0.11, "cluster": 15.25, "summarize": 0.07}
# Production's mean link and synthesize run time: an event is published when its step's runs
# end, not when they start.
RUN_MINUTES = 5.5
CADENCE_SLACK = 0.03
CADENCE_COST_CAP = 30.0
CADENCE_LATENCY_HOURS = 2.0
# Which cadence wins a tie on last-week recall: the simpler to ship.
SIMPLER = ("hourly", "link-hourly", "hourly-recheck")
WEEK_DAYS = 7
# Float slack for the rule's limits, so a score exactly at a limit passes it.
_EPS = 1e-9


def _at(raw: str) -> datetime:
    return datetime.fromisoformat(raw)


def cadence_month(summary: Mapping[str, Any], daily: Mapping[str, Any]) -> dict[str, float]:
    """Projected monthly cost by stage, unrounded, and the total. Link and cluster scale by
    uncached spend over `daily`'s; summarize by events created, one summary each."""
    mine, base = summary["cost_usd_uncached"], daily["cost_usd_uncached"]
    month: dict[str, float] = {}
    for stage in ("link", "cluster"):
        ratio = mine.get(stage, 0.0) / base[stage] if base.get(stage) else 1.0
        month[stage] = ARRANGEMENT_MONTH[stage] * ratio
    created, base_created = summary["events_created_in_replay"], daily["events_created_in_replay"]
    month["summarize"] = ARRANGEMENT_MONTH["summarize"] * (
        created / base_created if base_created else 1.0
    )
    month["total"] = month["link"] + month["cluster"] + month["summarize"]
    return month


def _created(event: Mapping[str, Any]) -> datetime | None:
    step = event.get("created_step")
    return _at(step) if event.get("created_in_replay") and step else None


def latency_hours(
    events: Sequence[Mapping[str, Any]], fetched: Mapping[str, datetime], last_day: datetime
) -> list[float]:
    """Fetch-to-publish latency per event the replay created: from the earliest fetch among
    the stories it was created with to its creating step, plus `RUN_MINUTES`. An event whose
    stories were all fetched on the window's last day is left out: the window's end cuts
    those off differently in each cadence."""
    out = []
    for e in events:
        created = _created(e)
        if created is None:
            continue
        founding = [u for u, s in e.get("story_steps", {}).items() if _at(s) == created]
        if not founding:
            continue
        first = min(fetched[u] for u in founding)
        if first >= last_day:
            continue
        out.append((created - first).total_seconds() / 3600 + RUN_MINUTES / 60)
    return out


def nearest_rank(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def latency_figures(hours: Sequence[float]) -> dict[str, Any]:
    if not hours:
        return {"events": 0, "median_hours": None, "p90_hours": None}
    return {
        "events": len(hours),
        "median_hours": statistics.median(hours),
        "p90_hours": nearest_rank(hours, 0.9),
    }


def summary_share(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Of the events the replay created, how many gained a story at a later step: a summary
    is written once (D-3040.6), so these are the ones whose summary would miss a story."""
    created = [(e, at) for e in events if (at := _created(e)) is not None]
    later = sum(1 for e, at in created if any(_at(s) > at for s in e["story_steps"].values()))
    return {
        "events_created": len(created),
        "gain_a_story_later": later,
        "share": round(later / len(created), 4) if created else None,
    }


def _rejection_kind(verdict: Mapping[str, Any]) -> str:
    if verdict["note"] == "no-candidates":
        return "rejected_no_candidates"
    return {"classifier": "rejected_classifier", "model": "rejected_link_call"}.get(
        verdict["decided_by"], "rejected_other"
    )


def late_films(
    stories: Sequence[Mapping[str, Any]],
    labels: Mapping[str, Mapping[str, Any]],
    films_added: Mapping[str, str],
) -> dict[str, Any]:
    """Should-publish stories whose film entered the catalog after their fetch, and those
    judged before it entered: how their first verdict went, and how they ended. A film added
    at or after a verdict's instant was not offered at it (`without_films_ingested_after`)."""
    fetched_before = 0
    first: Counter[str] = Counter()
    end: Counter[str] = Counter()
    rechecked = 0
    for s in stories:
        label = labels.get(s["url"], {})
        added_raw = films_added.get(label.get("film_id") or "")
        if not label.get("should_publish") or added_raw is None:
            continue
        added = _at(added_raw)
        fetched_before += added > _at(s["fetched_at"])
        if s.get("first_verdict_at") is None or added < _at(s["first_verdict_at"]):
            continue
        verdict = s["first_verdict"]
        first[
            "linked_to_another_film" if verdict["status"] == "linked" else _rejection_kind(verdict)
        ] += 1
        rechecked += bool(s.get("rechecked"))
        on_film = s["link_status"] == "linked" and s["film_id"] == label["film_id"]
        if on_film:
            end["recovered_by_recheck" if s.get("rechecked") else "on_its_film"] += 1
        elif s["link_status"] == "linked":
            end["linked_to_another_film"] += 1
        else:
            end["lost"] += 1
    return {
        "fetched_before_film": fetched_before,
        "judged_before_film": sum(first.values()),
        "first_verdict": dict(sorted(first.items())),
        "rechecked": rechecked,
        "end": dict(sorted(end.items())),
    }


def week_windows(start: date, end: date) -> list[tuple[date, date]]:
    """The window's weeks from its start; none for a window of a week or less."""
    if (end - start).days <= WEEK_DAYS:
        return []
    out = []
    day = start
    while day < end:
        out.append((day, min(day + timedelta(days=WEEK_DAYS), end)))
        day += timedelta(days=WEEK_DAYS)
    return out


def cut_score(
    published: Sequence[PublishedEvent],
    events: Sequence[Mapping[str, Any]],
    urls: set[str],
) -> dict[str, Any] | None:
    """The event score over `urls` alone, true and published events cut to them, with the
    unrounded F1 and recall the rule reads. None when `urls` hold no true event."""
    cut = [
        PublishedEvent(key=p.key, film_id=p.film_id, created_at=p.created_at, story_urls=kept)
        for p in published
        if (kept := p.story_urls & urls)
    ]
    metrics = compute_event_metrics(cut, true_events(events, urls))
    if metrics is None:
        return None
    return {**event_score(metrics), "f1_exact": metrics.f1, "recall_exact": metrics.recall}


def qualifies(
    mine: Mapping[str, float],
    daily: Mapping[str, float],
    month_total: float,
    median_latency: float | None,
) -> dict[str, Any]:
    """D-3040.3's four tests on unrounded figures: event F1 and recall each no more than 0.03
    below `daily`'s, projected cost at most $30 a month, median latency at most 2 hours."""
    f1_below = daily["f1"] - mine["f1"]
    recall_below = daily["recall"] - mine["recall"]
    tests = {
        "f1": f1_below <= CADENCE_SLACK + _EPS,
        "recall": recall_below <= CADENCE_SLACK + _EPS,
        "cost": month_total <= CADENCE_COST_CAP + _EPS,
        "latency": median_latency is not None and median_latency <= CADENCE_LATENCY_HOURS + _EPS,
    }
    return {
        "f1_below_daily": round(f1_below, 4),
        "recall_below_daily": round(recall_below, 4),
        "month_total": round(month_total, 2),
        "median_latency_hours": None if median_latency is None else round(median_latency, 2),
        "tests": tests,
        "qualifies": all(tests.values()),
    }


def choose_cadence(reports: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The cadence to switch to (D-3040.3): among those that qualify, the higher event recall
    on the last week, and on a tie the simpler. None keeps `daily`."""
    qualified = [c for c, r in reports.items() if c != "daily" and r["qualifies"]]
    if not qualified:
        return None
    return max(qualified, key=lambda c: (reports[c]["last_week_recall"], -SIMPLER.index(c)))


def run_scores(
    rows: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    window: set[str],
    weeks: Mapping[tuple[date, date], set[str]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """A run's pooled event score over the window, and its score week by week."""
    published = published_events(rows)
    by_week = [
        {"from": a.isoformat(), "to": b.isoformat(), "event": cut_score(published, events, urls)}
        for (a, b), urls in weeks.items()
    ]
    return cut_score(published, events, window), by_week


def score_cadence(args: argparse.Namespace) -> dict[str, Any]:
    summary = json.loads((args.run / "summary.json").read_text())
    daily = json.loads((args.daily / "summary.json").read_text())
    if summary["window"] != daily["window"]:
        raise SystemExit("the daily replay must cover the same window")
    if daily.get("cadence", "daily") != "daily":
        raise SystemExit(f"{args.daily} is not a daily replay")
    if summary["arrangement"] != daily["arrangement"]:
        raise SystemExit("the daily replay must replay the same arrangement")
    if summary.get("service") or daily.get("service"):
        raise SystemExit("a cadence is scored on the saved scores and ranks, not --service")
    if summary.get("hold_out") or daily.get("hold_out"):
        raise SystemExit("this scores the training weeks; a hold-out run is NEU-3038's")
    start = date.fromisoformat(summary["window"]["from"])
    end = date.fromisoformat(summary["window"]["to"])
    rows = [r for r in read_jsonl(args.rows) if in_window(r, start, end)]
    window = {r["url"] for r in rows}
    fetched = {r["url"]: _at(r["fetched_at"]) for r in rows}
    weeks = {
        (a, b): {r["url"] for r in rows if in_window(r, a, b)} for a, b in week_windows(start, end)
    }
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    events = read_jsonl(args.events)

    mine_rows = read_run_events(args.run)
    mine, mine_weeks = run_scores(mine_rows, events, window, weeks)
    base, base_weeks = run_scores(read_run_events(args.daily), events, window, weeks)
    if mine is None or base is None:
        raise SystemExit("the window holds no true event: the score is undefined")
    month = cadence_month(summary, daily)
    last_day = datetime.combine(end - timedelta(days=1), time(), tzinfo=UTC)
    latency = latency_figures(latency_hours(mine_rows, fetched, last_day))
    stories = read_run_events(args.run, "stories.jsonl")
    films_added = json.loads((args.run / "films_added.json").read_text())
    rule = qualifies(
        {"f1": mine["f1_exact"], "recall": mine["recall_exact"]},
        {"f1": base["f1_exact"], "recall": base["recall_exact"]},
        month["total"],
        latency["median_hours"],
    )
    last_week = mine_weeks[-1]["event"] if mine_weeks else mine
    return {
        "cadence": summary.get("cadence", "daily"),
        "arrangement": summary["arrangement"]["name"],
        "window": summary["window"],
        "stories": len(window),
        "steps": summary.get("steps"),
        "event": _public(mine),
        "event_by_week": [{**w, "event": _public(w["event"])} for w in mine_weeks],
        "daily_event": _public(base),
        "daily_event_by_week": [{**w, "event": _public(w["event"])} for w in base_weeks],
        "last_week_recall": last_week["recall_exact"] if last_week else None,
        "month": {k: round(v, 2) for k, v in month.items()},
        "cluster_calls": {
            "cadence": summary.get("cluster_calls"),
            "daily": daily.get("cluster_calls"),
        },
        "latency": {k: round(v, 2) if isinstance(v, float) else v for k, v in latency.items()},
        "late_films": late_films(stories, labels, films_added),
        "recheck": summary.get("recheck"),
        "summaries": summary_share(mine_rows),
        "spend": {
            "spent": round(sum(summary["cost_usd"].values()), 4),
            "uncached": round(sum(summary["cost_usd_uncached"].values()), 4),
            "by_stage_uncached": summary["cost_usd_uncached"],
        },
        "ranking_gaps": summary["tally"].get("ranking_gaps"),
        "rule": rule,
        "qualifies": rule["qualifies"],
    }


def _public(score: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """A score without its unrounded figures, which only the rule reads."""
    return None if score is None else {k: v for k, v in score.items() if "exact" not in k}


def cadence_rule(args: argparse.Namespace) -> dict[str, Any]:
    reports = [json.loads(p.read_text()) for p in args.reports]
    by_cadence: dict[str, dict[str, Any]] = {}
    for r in reports:
        if r["cadence"] in by_cadence and r["cadence"] != "daily":
            raise SystemExit(f"two reports for {r['cadence']}")
        by_cadence[r["cadence"]] = r
    chosen = choose_cadence(by_cadence)
    return {
        "cadences": {
            c: {
                "window": r["window"],
                "qualifies": r["qualifies"],
                "tests": r["rule"]["tests"],
                "last_week_recall": r["last_week_recall"],
            }
            for c, r in sorted(by_cadence.items())
            if c != "daily"
        },
        "switch_to": chosen,
        "decision": f"switch to {chosen}" if chosen else "keep the daily cadence",
    }


# --- The no-news filter (NEU-3046, spec D-3046.10, D-3046.11) ------------------------------

# `skip`'s projected cluster month (NEU-3056: $12.97 in all, less the other stages' $0.18).
SKIP_CLUSTER_MONTH = 12.79
FILTER_ARRANGEMENT = f"{CONTROL}-skip"


def filter_run_report(
    summary: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    truth: Sequence[TrueEvent],
    labels: Mapping[str, Mapping[str, Any]],
    window: set[str],
) -> dict[str, Any]:
    published = published_events(events)
    metrics = compute_event_metrics(published, truth)
    assert metrics is not None  # truth is not empty
    kept = len(clustered_on(events))
    calls = summary.get("calls", {}).get("cluster", 0)
    calls += summary.get("cached_calls", {}).get("cluster", 0)
    return {
        "event": event_score(metrics),
        "f1_exact": metrics.f1,
        "story": story_scores(published, labels, window),
        "pre_model_rejected": summary["tally"].get("pre_model_rejected", {}),
        "stories_to_cluster": kept + sum(summary.get("cluster_rejections", {}).values()),
        "stories_kept": kept,
        "cluster_calls": calls,
        "cluster_cost_exact": cluster_cost(summary),
    }


def score_filter(args: argparse.Namespace) -> dict[str, Any]:
    """D-3046.10's two replays of `skip`, without the filter and with it, and D-3046.11's ship
    rule on them: at most one fewer true event, event F1 at most 0.015 lower and an uncached
    cluster cost at least 10% lower, decided unrounded."""
    runs = {"without": args.without, "with": args.with_}
    summaries = {k: json.loads((p / "summary.json").read_text()) for k, p in runs.items()}
    for key, summary in summaries.items():
        if summary.get("hold_out"):
            raise SystemExit(f"the {key} run is a hold-out run: this scores the training week")
        if summary["arrangement"]["name"] != FILTER_ARRANGEMENT:
            raise SystemExit(f"the {key} run is not {FILTER_ARRANGEMENT}")
    if summaries["without"]["window"] != summaries["with"]["window"]:
        raise SystemExit("both runs must cover the same window")
    window = summaries["without"]["window"]
    start, end = date.fromisoformat(window["from"]), date.fromisoformat(window["to"])
    rows = [r for r in read_jsonl(args.rows) if in_window(r, start, end)]
    window_urls = {r["url"] for r in rows}
    labels = {r["url"]: r for r in read_jsonl(args.labels)}
    truth = true_events(read_jsonl(args.events), window_urls)
    if not truth:
        raise SystemExit("no true event in the window")
    reports = {
        k: filter_run_report(summaries[k], read_run_rows(p, "events"), truth, labels, window_urls)
        for k, p in runs.items()
    }

    def figures(r: Mapping[str, Any]) -> dict[str, float]:
        return {"found": r["event"]["found"], "f1": r["f1_exact"], "cost": r["cluster_cost_exact"]}

    without, with_ = figures(reports["without"]), figures(reports["with"])
    rule = ship_rule(without, with_)
    ratio = with_["cost"] / without["cost"] if without["cost"] else None
    for r in reports.values():
        r.pop("f1_exact")
        r["cluster_cost_exact"] = round(r["cluster_cost_exact"], 4)
    return {
        "window": window,
        "true_events": len(truth),
        "runs": reports,
        "removed": {
            "stories_to_cluster": reports["without"]["stories_to_cluster"]
            - reports["with"]["stories_to_cluster"],
            "cluster_calls": reports["without"]["cluster_calls"] - reports["with"]["cluster_calls"],
        },
        "saving": None if ratio is None else round(1 - ratio, 4),
        "month": {
            "without": round(SKIP_CLUSTER_MONTH + OTHER_MONTH, 2),
            "with": None if ratio is None else round(SKIP_CLUSTER_MONTH * ratio + OTHER_MONTH, 2),
        },
        "ship_rule": rule,
        "verdict": "ship" if rule["passes"] else "no",
    }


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
    ex = sub.add_parser("extraction")
    ex.add_argument("--runs", type=Path, required=True, help="three runs each of control and arms")
    ex.add_argument("--rows", type=Path, required=True)
    ex.add_argument("--labels", type=Path, required=True)
    ex.add_argument("--events", type=Path, required=True)
    cad = sub.add_parser("cadence")
    cad.add_argument("--run", type=Path, required=True, help="a cadence's replay")
    cad.add_argument("--daily", type=Path, required=True, help="daily's replay, same window")
    cad.add_argument("--rows", type=Path, required=True)
    cad.add_argument("--labels", type=Path, required=True)
    cad.add_argument("--events", type=Path, required=True)
    cad.add_argument("--out", type=Path, default=None, help="also write the report here")
    rule = sub.add_parser("cadence-rule")
    rule.add_argument("--reports", type=Path, nargs="+", required=True, help="cadence reports")
    flt = sub.add_parser("filter")
    flt.add_argument("--without", type=Path, required=True, help="the replay with today's scores")
    flt.add_argument("--with", dest="with_", type=Path, required=True, help="… with the winner's")
    flt.add_argument("--rows", type=Path, required=True)
    flt.add_argument("--labels", type=Path, required=True)
    flt.add_argument("--events", type=Path, required=True)
    flt.add_argument("--out", type=Path, default=None, help="also write the report here")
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
    commands = {
        "replay": score_replay,
        "steps": steps,
        "identity": identity,
        "pools": pools,
        "extraction": extraction,
        "cadence": score_cadence,
        "cadence-rule": cadence_rule,
        "filter": score_filter,
    }
    report = commands[args.command](args)
    text = json.dumps(report, indent=2)
    if getattr(args, "out", None):
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
