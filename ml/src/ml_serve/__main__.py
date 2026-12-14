"""`python -m ml_serve <command>` (NEU-3047).

    serve   [--host H] [--port P]       the inference service, models from `ML_MODELS_DIR`
    parity  --rows R --credits C --spans S --news N --ranks K [--models-dir D]
                                        exact parity with the hold-out's frozen files (D-3047.13)
    stage   --tagger DIR --news FILE --ranker FILE --out DIR
                                        copy the three models into the manifest's layout

**parity** scores the hold-out's rows through `Scorer.score`, the function `/score` calls, with
the frozen spans given as input, so it makes no tagger call. Every story's news score must equal
the frozen file's within 1e-6 and every story's ranked order must be the frozen one; it exits 1
on any difference. Only this command takes spans as input. The endpoint never does.

**stage** lays the frozen files out as `ml/models.toml` names them, under `--out`, and checks
every checksum: the directory to upload to the release and copy to the host volume.
"""

import argparse
import json
import shutil
import sys
from collections import defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from ml_serve.manifest import (
    DEFAULT_MANIFEST,
    DEFAULT_MODELS_DIR,
    Manifest,
    load_manifest,
    verify,
)
from ml_serve.scoring import Scorer
from spike_ml.contract import Row, read_jsonl

TOLERANCE = 1e-6


def _no_tagger(path: str, label: str, threshold: float):  # type: ignore[no-untyped-def]
    """Parity gives the spans: the tagger's files are checked, never loaded."""

    def spans(texts: Sequence[str]) -> Iterator[list[str]]:
        raise RuntimeError("parity never tags")

    return spans


def request_stories(rows: Sequence[Row], credits: Sequence[Row], day: str) -> list[Row]:
    """The hold-out's rows for one day as `/score` takes them: each candidate with its credit
    state on that day attached, as `upmovies.link.premodel` attaches production's."""
    states = {r["film_id"]: r for r in credits if day in r["days"]}
    out = []
    for row in rows:
        candidates = []
        for c in row["candidates"]:
            state = states.get(c["film_id"])
            credit = (
                None
                if state is None
                else {
                    "cast": state["cast"],
                    "crew": state["crew"],
                    "companies": state["companies"],
                    "collection": state.get("collection"),
                }
            )
            candidates.append({**c, "credits": credit})
        out.append(
            {"id": row["url"], "title": row["title"], "dek": row["dek"], "candidates": candidates}
        )
    return out


def parity(
    scorer: Scorer,
    rows: Sequence[Row],
    credits: Sequence[Row],
    spans: dict[str, Any],
    news: dict[str, float],
    ranks: dict[str, list[str]],
) -> dict[str, Any]:
    by_day: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        if row["candidates"]:
            by_day[row["day"]].append(row)
    scored = news_diff = order_diff = rejected = 0
    examples: list[dict[str, Any]] = []
    for day, day_rows in sorted(by_day.items()):
        stories = request_stories(day_rows, credits, day)
        for s in scorer.score(day, stories, spans=spans, rank_all=True):
            scored += 1
            rejected += s.rejected
            frozen = news.get(s.id)
            if frozen is None or abs(s.news_score - frozen) > TOLERANCE:
                news_diff += 1
                if len(examples) < 10:
                    examples.append({"url": s.id, "news": [s.news_score, frozen]})
            if s.film_ids != ranks.get(s.id):
                order_diff += 1
                if len(examples) < 10:
                    examples.append({"url": s.id, "order": [s.film_ids, ranks.get(s.id)]})
    return {
        "stories_scored": scored,
        "classifier_rejections": rejected,
        "news_score_differences": news_diff,
        "ranked_order_differences": order_diff,
        "tolerance": TOLERANCE,
        "examples": examples,
        "parity": news_diff == 0 and order_diff == 0,
    }


def stage(manifest: Manifest, sources: dict[str, Path], out: Path) -> None:
    """Copy each model's files from its source (a directory, or the one file) into
    `out/<dir>/`, then verify the lot."""
    for entry in manifest.entries():
        src = sources[entry.key]
        target = out / entry.dir
        target.mkdir(parents=True, exist_ok=True)
        for f in entry.files:
            origin = src / f.path if src.is_dir() else src
            shutil.copy2(origin, target / f.path)
    verify(manifest, out)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ml_serve", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    par = sub.add_parser("parity")
    par.add_argument("--rows", type=Path, required=True)
    par.add_argument("--credits", type=Path, required=True)
    par.add_argument("--spans", type=Path, required=True)
    par.add_argument("--news", type=Path, required=True)
    par.add_argument("--ranks", type=Path, required=True)
    par.add_argument("--models-dir", type=Path, default=DEFAULT_MODELS_DIR)
    st = sub.add_parser("stage")
    st.add_argument("--tagger", type=Path, required=True, help="the tagger's directory")
    st.add_argument("--news", type=Path, required=True, help="news.joblib")
    st.add_argument("--ranker", type=Path, required=True, help="the ranker's .joblib")
    st.add_argument("--out", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    manifest = load_manifest(args.manifest)
    if args.command == "serve":
        import os

        import uvicorn

        from ml_serve.app import create_app

        os.environ["ML_MANIFEST"] = str(args.manifest)
        # A start-up failure (a missing file, a wrong checksum) ends the process non-zero.
        uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")
        return 0
    if args.command == "stage":
        stage(manifest, {"tagger": args.tagger, "news": args.news, "ranker": args.ranker}, args.out)
        print(f"staged and verified the three models under {args.out}")
        return 0
    scorer = Scorer.load(manifest, args.models_dir, tagger_loader=_no_tagger)
    report = parity(
        scorer,
        read_jsonl(args.rows),
        read_jsonl(args.credits),
        {r["url"]: r["spans"] for r in read_jsonl(args.spans)},
        {r["url"]: float(r["score"]) for r in read_jsonl(args.news)},
        {r["url"]: r["film_ids"] for r in read_jsonl(args.ranks)},
    )
    print(json.dumps(report, indent=2))
    return 0 if report["parity"] else 1


if __name__ == "__main__":
    sys.exit(main())
