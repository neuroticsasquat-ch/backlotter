"""`python -m spike_ml <command>`, run through `task ml:run -- <command> …` (NEU-3037).

    tag     --tagger gliner|spacy --rows R --out O    tag every story, match spans to candidates
    match   --spans S --rows R --out O                match another tagger's spans (Haiku's)
    recall  --rows R [--labels L] --tagged T…         title recall of each tagged file
    news    --fixture F --training T --labels L --out-dir D
                                                      fit, score out of fold, pick the cut-off
    rank    --fixture F --training T --labels L --spans-fixture S --spans-training S
            --out-dir D                               the same for the candidate ranker
    apply   --model M --rows R [--spans S] --out O    a saved model on new rows (the hold-out)
    finetune --rows R --labels L --haiku H [--history Y] --out-dir D
                                                      fine-tune GLiNER on the training weeks

Reports go to stdout as JSON, and beside the outputs as `<name>.report.json`.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression

from spike_ml.contract import read_jsonl, should_publish, story_text, write_jsonl
from spike_ml.finetune import examples, history_examples
from spike_ml.learn import (
    news_out_of_fold,
    news_pipeline,
    news_report,
    rank_matrix,
    rank_out_of_fold,
    rank_report,
    ranked,
)
from spike_ml.tag import GLINER_MODEL, match_rows, tag_rows, title_recall

BATCH = 8


def _report(out: Path, report: dict[str, Any]) -> None:
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


def _labels(path: Path | None) -> dict[str, dict[str, Any]]:
    return {r["url"]: r for r in read_jsonl(path)} if path else {}


def cmd_news(args: argparse.Namespace) -> None:
    rows = read_jsonl(args.fixture) + read_jsonl(args.training)
    labels = _labels(args.labels)
    y = np.array([int(should_publish(r, labels)) for r in rows])
    undecided = np.array([r["rule"]["outcome"] != "reject" for r in rows])
    reports: dict[str, Any] = {}
    scores: dict[str, np.ndarray] = {}
    for variant in ("words", "words+chars"):
        scores[variant] = news_out_of_fold(rows, y, variant)
        reports[variant] = news_report(rows, y, scores[variant], undecided)
    simple, richer = reports["words"]["training"], reports["words+chars"]["training"]
    better = richer["rejects_of_not_should_publish"] > simple["rejects_of_not_should_publish"]
    chosen = "words+chars" if better else "words"
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(
        args.out_dir / "news.scores.jsonl",
        (
            {"url": r["url"], "score": round(float(s), 6)}
            for r, s in zip(rows, scores[chosen], strict=True)
        ),
    )
    final = news_pipeline(chosen).fit([story_text(r) for r in rows], y)
    joblib.dump(
        {"kind": "news", "variant": chosen, "pipeline": final}, args.out_dir / "news.joblib"
    )
    _report(
        args.out_dir / "news.report.json",
        {"chosen": chosen, "cutoff": reports[chosen]["cutoff"], "variants": reports},
    )


def cmd_rank(args: argparse.Namespace) -> None:
    rows = read_jsonl(args.fixture) + read_jsonl(args.training)
    labels = _labels(args.labels)
    spans = {r["url"]: r for p in (args.spans_fixture, args.spans_training) for r in read_jsonl(p)}
    x, y, owner = rank_matrix(rows, labels, spans)
    scores = rank_out_of_fold(rows, x, y, owner)
    ranks = ranked(rows, scores, owner)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.out_dir / "rank.ranks.jsonl", ranks)
    final = LogisticRegression(class_weight="balanced", max_iter=4000).fit(x, y)
    joblib.dump({"kind": "rank", "model": final}, args.out_dir / "rank.joblib")
    report = rank_report(rows, labels, ranks)
    report["coefficients"] = [round(float(c), 4) for c in final.coef_[0]]
    _report(args.out_dir / "rank.report.json", report)


def cmd_finetune(args: argparse.Namespace) -> None:
    """GLiNER, fine-tuned on the training weeks' derived span labels, with the learning rates
    GLiNER's own fine-tuning example uses. Saved to `<out-dir>/gliner-ft` for `tag --model`."""
    from gliner import GLiNER

    haiku = {r["url"]: r["spans"] for r in read_jsonl(args.haiku)}
    training = examples(read_jsonl(args.rows), _labels(args.labels), haiku)
    history = history_examples(read_jsonl(args.history)) if args.history else []
    data = training + history
    model = GLiNER.from_pretrained(GLINER_MODEL)
    out = args.out_dir / "gliner-ft"
    steps = args.epochs * -(-len(data) // BATCH)
    model.train_model(
        train_dataset=data,
        eval_dataset=None,
        output_dir=str(args.out_dir / "gliner-ft-checkpoints"),
        learning_rate=5e-6,
        others_lr=1e-5,
        weight_decay=0.01,
        per_device_train_batch_size=BATCH,
        max_steps=steps,
        save_steps=steps,
        save_total_limit=1,
        focal_loss_alpha=0.75,
        focal_loss_gamma=2,
        use_cpu=True,
        dataloader_num_workers=0,
    )
    model.save_pretrained(str(out))
    _report(
        args.out_dir / "gliner-ft.report.json",
        {
            "base": GLINER_MODEL,
            "examples": {"training_weeks": len(training), "history": len(history)},
            "epochs": args.epochs,
            "steps": steps,
        },
    )


def cmd_apply(args: argparse.Namespace) -> None:
    saved = joblib.load(args.model)
    rows = read_jsonl(args.rows)
    if saved["kind"] == "news":
        scores = saved["pipeline"].predict_proba([story_text(r) for r in rows])[:, 1]
        n = write_jsonl(
            args.out,
            (
                {"url": r["url"], "score": round(float(s), 6)}
                for r, s in zip(rows, scores, strict=True)
            ),
        )
    else:
        spans = {r["url"]: r for r in read_jsonl(args.spans)} if args.spans else {}
        x, _, owner = rank_matrix(rows, {}, spans)
        n = write_jsonl(args.out, ranked(rows, saved["model"].predict_proba(x)[:, 1], owner))
    print(f"wrote {n} rows to {args.out}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="spike_ml", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    tag = sub.add_parser("tag")
    tag.add_argument("--tagger", choices=("gliner", "spacy"), required=True)
    tag.add_argument("--rows", type=Path, required=True)
    tag.add_argument("--out", type=Path, required=True)
    tag.add_argument("--model", help="a fine-tuned GLiNER's directory")
    match = sub.add_parser("match")
    match.add_argument("--spans", type=Path, required=True)
    match.add_argument("--rows", type=Path, required=True)
    match.add_argument("--out", type=Path, required=True)
    recall = sub.add_parser("recall")
    recall.add_argument("--rows", type=Path, required=True)
    recall.add_argument("--labels", type=Path)
    recall.add_argument("--tagged", type=Path, nargs="+", required=True)
    for name in ("news", "rank"):
        p = sub.add_parser(name)
        p.add_argument("--fixture", type=Path, required=True)
        p.add_argument("--training", type=Path, required=True)
        p.add_argument("--labels", type=Path, required=True)
        p.add_argument("--out-dir", type=Path, required=True)
        if name == "rank":
            p.add_argument("--spans-fixture", type=Path, required=True)
            p.add_argument("--spans-training", type=Path, required=True)
    ft = sub.add_parser("finetune")
    ft.add_argument("--rows", type=Path, required=True)
    ft.add_argument("--labels", type=Path, required=True)
    ft.add_argument("--haiku", type=Path, required=True, help="Haiku 5.5's title spans")
    ft.add_argument("--history", type=Path, help="production's linked stories before them")
    ft.add_argument("--out-dir", type=Path, required=True)
    ft.add_argument("--epochs", type=int, default=3)
    apply = sub.add_parser("apply")
    apply.add_argument("--model", type=Path, required=True)
    apply.add_argument("--rows", type=Path, required=True)
    apply.add_argument("--spans", type=Path)
    apply.add_argument("--out", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "tag":
        n = write_jsonl(args.out, tag_rows(read_jsonl(args.rows), args.tagger, args.model))
        print(f"wrote {n} rows to {args.out}")
    elif args.command == "match":
        spans = {r["url"]: r["spans"] for r in read_jsonl(args.spans)}
        n = write_jsonl(args.out, match_rows(read_jsonl(args.rows), spans))
        print(f"wrote {n} rows to {args.out}")
    elif args.command == "recall":
        rows, labels = read_jsonl(args.rows), _labels(args.labels)
        report = {
            str(path): title_recall(rows, labels, {r["url"]: r for r in read_jsonl(path)})
            for path in args.tagged
        }
        print(json.dumps(report, indent=2))
    elif args.command == "news":
        cmd_news(args)
    elif args.command == "rank":
        cmd_rank(args)
    elif args.command == "finetune":
        cmd_finetune(args)
    else:
        cmd_apply(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
