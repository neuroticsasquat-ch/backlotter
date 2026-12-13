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
"""

import argparse
import json
import sys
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
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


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
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    report = score_replay(args) if args.command == "replay" else steps(args)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
