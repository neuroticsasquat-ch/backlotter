"""The hold-out's window, pool and rulings file (NEU-3038, D-3038.1, D-3038.7, D-3038.10).

No model call and no database: every command reads files the earlier steps wrote. Run it in
the container:

    task shell
    python scripts/spike_pool.py window --rows spike-data/holdout/window.jsonl \
        --from 2026-12-07 --to <E> --out spike-data/holdout/window.json
    python scripts/spike_pool.py build --rows spike-data/holdout/window.jsonl \
        --runs replays/3038 --labels spike-data/holdout/opus.labels.jsonl \
        --out spike-data/holdout/pool.jsonl
    python scripts/spike_pool.py rulings --rows spike-data/holdout/window.jsonl \
        --pool spike-data/holdout/pool.jsonl --labels spike-data/holdout/opus.labels.jsonl \
        --stories spike-data/holdout/stories_rulings.json \
        --events spike-data/holdout/event_rulings.json \
        --window spike-data/holdout/window.json --freeze-commit <sha> \
        --label-calls spike-data/holdout/opus.labels.calls.jsonl \
            spike-data/holdout/opus.events.calls.jsonl --spend-before 50.81 \
        --out tests/fixtures/link/holdout_rulings.json

**`window`** fixes the window (D-3038.1): `[--from, --to)`, cut back a day at a time while it
holds more than `--cap` stories with a candidate set, written with its counts before any model
call. A row is in a day by its `fetched_at`, as the export and the replay select them.

**`build`** writes the pool (D-3038.7): every window story in a published event of any run
under `--runs`, every story Opus labels should-publish, and `--sample` stories drawn with
`--seed` from the rest that have a candidate set. One row per story, in fetch order, with
`sources`: what put it in the pool. Neither review page reads `sources`.

**`rulings`** merges the pool, Opus's labels and the two review pages' downloads into the
committed rulings file (D-3038.10). It carries no story text, and refuses a pooled story with
no ruling or a should-publish one with no event. Each row's `pooled_by` says what put it in the
pool (`published`, `opus`, `random`), never which run. It also carries the label spend, from
the labeller's calls files, and the spike's spend before the reading, so the scorer reports the
spend against the cap (D-3038.15). The random draw is from stories with a candidate set: one
with none is about no candidate, so it cannot be should-publish.
"""

import argparse
import gzip
import json
import random
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

POOL_SEED = 3038
POOL_SAMPLE = 200
WINDOW_CAP = 3000
SPEND_CAP = 120.0

Row = Mapping[str, Any]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Split on newlines only: `splitlines` also breaks on U+2028, which story text holds."""
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


def write_jsonl(rows: Iterable[Row], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def fetched_day(row: Row) -> date:
    return datetime.fromisoformat(row["fetched_at"]).astimezone(UTC).date()


# --- The window (D-3038.1) ------------------------------------------------------------------


def fix_window(rows: Sequence[Row], start: date, end: date, cap: int) -> dict[str, Any]:
    """`[start, end)`, its last day dropped while the window holds more than `cap` stories with
    a candidate set. Refuses a window that cannot be cut to the cap."""
    by_day = Counter(fetched_day(r) for r in rows if r["candidates"])
    while sum(n for d, n in by_day.items() if start <= d < end) > cap:
        end -= timedelta(days=1)
        if end <= start:
            raise SystemExit(f"no window from {start} holds at most {cap} stories")
    days = [start + timedelta(days=n) for n in range((end - start).days)]
    inside = [r for r in rows if start <= fetched_day(r) < end]
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "stories": sum(1 for r in inside if r["candidates"]),
        "stories_without_candidates": sum(1 for r in inside if not r["candidates"]),
        "by_day": {d.isoformat(): by_day.get(d, 0) for d in days},
        "cap": cap,
    }


def in_window(rows: Sequence[Row], window: Row) -> list[Row]:
    start, end = date.fromisoformat(window["from"]), date.fromisoformat(window["to"])
    return [r for r in rows if start <= fetched_day(r) < end]


# --- The pool (D-3038.7) --------------------------------------------------------------------


def published_urls(runs: Iterable[Path]) -> set[str]:
    """Every story URL in a published event of any run."""
    urls: set[str] = set()
    for run in runs:
        for event in read_events(run):
            urls.update(event["story_urls"])
    return urls


def read_events(run: Path) -> list[dict[str, Any]]:
    """A run's published events, plain or gzipped (the committed copies are gzipped)."""
    plain, packed = run / "events.jsonl", run / "events.jsonl.gz"
    if plain.exists():
        return read_jsonl(plain)
    text = gzip.decompress(packed.read_bytes()).decode()
    return [json.loads(line) for line in text.split("\n") if line.strip()]


def run_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if (p / "summary.json").exists())


def build_pool(
    rows: Sequence[Row],
    published: set[str],
    opus_should_publish: set[str],
    *,
    seed: int = POOL_SEED,
    sample: int = POOL_SAMPLE,
) -> list[dict[str, Any]]:
    """The pooled stories in fetch order, each with what put it there. The draw is from the
    window's stories with a candidate set that neither a run nor Opus put in the pool, sorted
    by URL first so the same seed draws the same stories whatever the rows' order."""
    window = {r["url"] for r in rows}
    sources: dict[str, list[str]] = {}
    for url in sorted(published & window):
        sources.setdefault(url, []).append("published")
    for url in sorted(opus_should_publish & window):
        sources.setdefault(url, []).append("opus")
    rest = sorted(r["url"] for r in rows if r["candidates"] and r["url"] not in sources)
    for url in random.Random(seed).sample(rest, min(sample, len(rest))):
        sources[url] = ["random"]
    ordered = sorted((r for r in rows if r["url"] in sources), key=lambda r: r["fetched_at"])
    return [
        {"url": r["url"], "story_id": r.get("story_id"), "sources": sources[r["url"]]}
        for r in ordered
    ]


# --- The rulings file (D-3038.10) -----------------------------------------------------------


def merge_rulings(
    *,
    rows: Sequence[Row],
    pool: Sequence[Row],
    labels: Sequence[Row],
    stories: Sequence[Row],
    events: Sequence[Row],
    window: Row,
    freeze_commit: str,
    seed: int,
    spend: Row | None = None,
) -> dict[str, Any]:
    """One row per pooled story with Opus's proposal and Tom's two rulings. Raises when a
    pooled story has no pass-1 ruling or a should-publish one has no event."""
    by_url = {r["url"]: r for r in rows}
    opus = {lab["url"]: lab for lab in labels}
    ruled = {r["url"]: r for r in stories}
    slugs = {e["url"]: e["event"] for e in events}
    missing = [p["url"] for p in pool if p["url"] not in ruled]
    if missing:
        raise SystemExit(f"{len(missing)} pooled stories have no pass-1 ruling: {missing[:3]}")
    no_event = [
        p["url"] for p in pool if ruled[p["url"]]["should_publish"] and p["url"] not in slugs
    ]
    if no_event:
        raise SystemExit(f"{len(no_event)} should-publish stories have no event: {no_event[:3]}")
    out = []
    for p in pool:
        row, ruling, label = by_url[p["url"]], ruled[p["url"]], opus.get(p["url"], {})
        out.append(
            {
                "url": p["url"],
                "story_id": row.get("story_id"),
                "source": row.get("source"),
                "fetched_at": row["fetched_at"],
                "random": p["sources"] == ["random"],
                "pooled_by": list(p["sources"]),
                "opus": {
                    "film_id": label.get("film_id"),
                    "film_tmdb_id": label.get("film_tmdb_id"),
                    "production_news": label.get("production_news"),
                    "should_publish": bool(label.get("should_publish")),
                },
                "ruling": {
                    "film_id": ruling["film_id"],
                    "film_tmdb_id": ruling["film_tmdb_id"],
                    "production_news": ruling["production_news"],
                    "should_publish": ruling["should_publish"],
                    "event": slugs.get(p["url"]) if ruling["should_publish"] else None,
                    "note": ruling.get("note") or None,
                },
            }
        )
    return {
        "window": window,
        "freeze_commit": freeze_commit,
        "seed": seed,
        "spend": dict(spend or {}),
        "stories": out,
    }


def label_spend(paths: Iterable[Path]) -> float:
    """What the labeller's calls files record as spent."""
    return round(sum(r.get("cost_usd", 0.0) for p in paths for r in read_jsonl(p)), 4)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    win = sub.add_parser("window")
    win.add_argument("--rows", type=Path, required=True, help="spike_export.py window --hold-out")
    win.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    win.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    win.add_argument("--cap", type=int, default=WINDOW_CAP)
    win.add_argument("--out", type=Path, required=True)
    build = sub.add_parser("build")
    build.add_argument("--rows", type=Path, required=True)
    build.add_argument("--window", type=Path, required=True, help="window.json (D-3038.1)")
    build.add_argument("--runs", type=Path, required=True, help="a directory of replay runs")
    build.add_argument("--labels", type=Path, required=True, help="Opus's labels")
    build.add_argument("--seed", type=int, default=POOL_SEED)
    build.add_argument("--sample", type=int, default=POOL_SAMPLE)
    build.add_argument("--out", type=Path, required=True)
    rul = sub.add_parser("rulings")
    rul.add_argument("--rows", type=Path, required=True)
    rul.add_argument("--pool", type=Path, required=True)
    rul.add_argument("--labels", type=Path, required=True, help="Opus's labels")
    rul.add_argument("--stories", type=Path, required=True, help="the pass-1 page's download")
    rul.add_argument("--events", type=Path, required=True, help="the pass-2 page's download")
    rul.add_argument("--window", type=Path, required=True, help="window.json")
    rul.add_argument("--freeze-commit", required=True)
    rul.add_argument("--seed", type=int, default=POOL_SEED)
    rul.add_argument("--label-calls", type=Path, nargs="+", required=True, help="*.calls.jsonl")
    rul.add_argument("--spend-before", type=float, required=True, help="the spike's spend so far")
    rul.add_argument("--out", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    rows = read_jsonl(args.rows)
    if args.command == "window":
        window = fix_window(rows, args.start, args.end, args.cap)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(window, indent=2) + "\n")
        print(json.dumps(window, indent=2))
    elif args.command == "build":
        rows = in_window(rows, json.loads(args.window.read_text()))
        opus = {lab["url"] for lab in read_jsonl(args.labels) if lab["should_publish"]}
        pool = build_pool(
            rows,
            published_urls(run_dirs(args.runs)),
            opus,
            seed=args.seed,
            sample=args.sample,
        )
        write_jsonl(pool, args.out)
        counts = Counter(s for p in pool for s in p["sources"])
        print(f"{len(pool)} pooled stories: {dict(counts)}", file=sys.stderr)
    else:
        merged = merge_rulings(
            rows=rows,
            pool=read_jsonl(args.pool),
            labels=read_jsonl(args.labels),
            stories=json.loads(args.stories.read_text())["rulings"],
            events=json.loads(args.events.read_text())["events"],
            window=json.loads(args.window.read_text()),
            freeze_commit=args.freeze_commit,
            seed=args.seed,
            spend={
                "labels": label_spend(args.label_calls),
                "before": args.spend_before,
                "cap": SPEND_CAP,
            },
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n")
        ruled = sum(1 for s in merged["stories"] if s["ruling"]["should_publish"])
        print(f"{len(merged['stories'])} rulings, {ruled} should publish", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
