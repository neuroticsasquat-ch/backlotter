"""`python -m spike_ml <command>`, run through `task ml:run -- <command> …` (NEU-3037,
NEU-3039).

    tag     --tagger T [--model M] --rows R --out O [--device D]
                                                      tag every story, match spans to candidates,
                                                      and report CPU time and peak memory
    match   --spans S --rows R --out O                match another tagger's spans (Haiku's)
    recall  --rows R [--labels L] [--ceiling] --tagged T…
                                                      title recall of each tagged file
    news    --fixture F --training T --labels L --out-dir D
                                                      fit, score out of fold, pick the cut-off
    rank    --fixture F --training T --labels L --spans-fixture S --spans-training S
            [--credits C] --out-dir D                 the same for the candidate ranker
    apply   --model M --rows R [--spans S] [--credits C] --out O
                                                      a saved model on new rows (the hold-out)
    finetune --tagger T --history Y [--swap --catalog C --fixture F --labels L]
             [--archive A --archive-spans S] --out-dir D [--name N] [--device D]
                                                      fine-tune a tagger from its shipped checkpoint
    people  --rows R --credits C --out O              the candidate source keyed on people
    embed   --encoder E --rows R --out O [--device D]  sentence vectors for the near-duplicate
                                                      measures (NEU-3045)
    types   --fixture F --training T --archive A --labels L --types Y… --vectors V…
            --out-dir D [--models M] [--targets T] [--positions P] [--device D]
                                                      the no-news filters' out-of-fold scores
                                                      and the type models' figures (NEU-3046)
    final   --filter NAME (same inputs) --out-dir D   one filter fitted on every fold, for
                                                      `apply` (NEU-3046, D-3046.9)

Reports go to stdout as JSON, and beside the outputs as `<name>.report.json`.
"""

import argparse
import json
import random
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression

from spike_ml.contract import (
    hand_type,
    read_jsonl,
    read_types,
    should_publish,
    story_text,
    write_jsonl,
)
from spike_ml.embed import ENCODERS, dupe_text, embed_rows, hf_encoder
from spike_ml.finetune import (
    archive_examples,
    examples,
    history_examples,
    swap_titles,
    swapped,
    train_gliner,
    train_token,
)
from spike_ml.learn import (
    RANK_FEATURES,
    news_out_of_fold,
    news_pipeline,
    news_report,
    rank_matrix,
    rank_model,
    rank_out_of_fold,
    rank_report,
    ranked,
)
from spike_ml.people import PEOPLE_FEATURES, CreditBook, candidate_row, people_source
from spike_ml.story_types import (
    BASE_MODELS,
    FIXTURE,
    MODELS,
    POSITIONS,
    TARGETS,
    TUNED,
    TUNED_BASE,
    Story,
    average,
    average_probs,
    build_stories,
    classes_for,
    filter_name,
    fitter,
    labels_for,
    load_tuned,
    out_of_fold,
    predicted_types,
    score_of,
    sklearn_predictor,
    tuned_fitter,
    type_counts,
    type_metrics,
)
from spike_ml.tag import (
    TAGGERS,
    ceiling_spans,
    match_rows,
    tag_rows,
    title_misses,
    title_recall,
)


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
    """The candidate ranker, out of fold. `--credits` reads each candidate's credits rewound
    to the story's day (D-3039.1); `--people` adds the TMDB people, company and franchise
    features (D-3039.6); `--people-source` adds the people source's films to each story's
    candidates first (D-3039.8). Saved as `<out-dir>/<name>.joblib`."""
    rows = read_jsonl(args.fixture) + read_jsonl(args.training)
    if args.people_source:
        rows = with_people_candidates(rows, read_jsonl(args.people_source), args.credits)
    labels = _labels(args.labels)
    spans = {r["url"]: r for p in (args.spans_fixture, args.spans_training) for r in read_jsonl(p)}
    book = CreditBook.load(args.credits) if args.credits else None
    x, y, owner = rank_matrix(rows, labels, spans, book, people=args.people)
    scores = rank_out_of_fold(rows, x, y, owner, args.model)
    ranks = ranked(rows, scores, owner)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.out_dir / f"{args.name}.ranks.jsonl", ranks)
    final = rank_model(args.model).fit(x, y)
    joblib.dump(
        {"kind": "rank", "model": final, "people": args.people, "credits": bool(book)},
        args.out_dir / f"{args.name}.joblib",
    )
    report = rank_report(rows, labels, ranks)
    report["features"] = len(x[0])
    report["model"] = args.model
    if hasattr(final, "coef_"):
        names = list(RANK_FEATURES) + (list(PEOPLE_FEATURES) if args.people else [])
        report["coefficients"] = {
            n: round(float(c), 4) for n, c in zip(names, final.coef_[0], strict=True)
        }
    _report(args.out_dir / f"{args.name}.report.json", report)


def with_people_candidates(
    rows: Sequence[dict[str, Any]], offered: Sequence[dict[str, Any]], credits: Path | None
) -> list[dict[str, Any]]:
    """Each story's candidates with the people source's added films after them (D-3039.8)."""
    if credits is None:
        raise SystemExit("--people-source needs --credits for the added films' fields")
    book = CreditBook.load(credits)
    added = {r["url"]: r["added"] for r in offered}
    out = []
    for row in rows:
        extra = []
        for film_id in added.get(row["url"], ()):
            state = book.state(film_id, row["day"])
            if state is not None:
                extra.append(candidate_row(state, len(row["candidates"]) + len(extra) + 1))
        out.append({**row, "candidates": row["candidates"] + extra} if extra else row)
    return out


def cmd_augment(args: argparse.Namespace) -> None:
    """Pool 3's rows for the re-label (D-3039.7): the training stories labelled production
    news about no film that the people source adds a film to, each with its first
    `--max-candidates` candidates, as the training labels were asked, and the added films
    after them."""
    labels = _labels(args.labels)
    added = {r["url"]: r["added"] for r in read_jsonl(args.people)}
    book = CreditBook.load(args.credits)
    out = []
    for row in read_jsonl(args.rows):
        label = labels.get(row["url"])
        if not (label and label.get("production_news") is True and label.get("film_id") is None):
            continue
        if not added.get(row["url"]):
            continue
        kept = row["candidates"][: args.max_candidates]
        extra = [book.state(f, row["day"]) for f in added[row["url"]]]
        kept += [
            candidate_row(state, len(kept) + i)
            for i, state in enumerate((s for s in extra if s is not None), start=1)
        ]
        out.append({**row, "candidates": kept})
    n = write_jsonl(args.out, out)
    print(f"wrote {n} rows to {args.out}")


def cmd_people(args: argparse.Namespace) -> None:
    """The people source's films for every row (D-3039.7)."""
    book = CreditBook.load(args.credits)
    offered = people_source(read_jsonl(args.rows), book, min_score=args.min_score, top=args.top)
    n = write_jsonl(args.out, offered)
    print(f"wrote {n} rows to {args.out}")


def cmd_finetune(args: argparse.Namespace) -> None:
    """One fine-tune of a tagger from its shipped checkpoint (D-3039.3): on the history, the
    history plus its title-swapped copies (`--swap`, D-3039.14), or the Haiku-labelled
    archive (`--archive`, D-3039.16). Saved to `<out-dir>/<name>` for `tag --model`."""
    family, base = TAGGERS[args.tagger]
    parts: dict[str, int] = {}
    data: list[dict[str, Any]] = []
    archive_counts: dict[str, int] = {}
    if args.archive:
        spans = {r["url"]: r["spans"] for r in read_jsonl(args.archive_spans)}
        data, archive_counts = archive_examples(read_jsonl(args.archive), spans)
        parts["archive"] = len(data)
    else:
        history = history_examples(read_jsonl(args.history))
        data += history
        parts["history"] = len(history)
        if args.swap:
            fixture = read_jsonl(args.fixture)
            excluded = [r["labels"]["film_tmdb_id"] for r in fixture]
            excluded += [lab.get("film_tmdb_id") for lab in read_jsonl(args.labels)]
            titles = swap_titles(read_jsonl(args.catalog), excluded)
            copies = swapped(history, titles)
            data += copies
            parts["title_swapped"] = len(copies)
            parts["swap_titles"] = len(titles)
    if args.rows:
        haiku = {r["url"]: r["spans"] for r in read_jsonl(args.haiku)}
        weeks = examples(read_jsonl(args.rows), _labels(args.training_labels), haiku)
        data += weeks
        parts["training_weeks"] = len(weeks)
    name = args.name or f"{args.tagger}-ft"
    out = args.out_dir / name
    train = train_token if family == "token" else train_gliner
    done = train(base, data, out, epochs=args.epochs, device=args.device)
    _report(
        args.out_dir / f"{name}.report.json",
        {
            "tagger": args.tagger,
            "base": base,
            "examples": parts,
            "archive": archive_counts or None,
            "epochs": args.epochs,
            "device": args.device,
            **done,
        },
    )


def cmd_apply(args: argparse.Namespace) -> None:
    saved = joblib.load(args.model)
    rows = read_jsonl(args.rows)
    if saved["kind"] == "story-filter":
        scores = apply_filter(saved, rows, args.model.parent, args.device)
        n = write_jsonl(
            args.out,
            (
                {"url": r["url"], "score": round(float(s), 6)}
                for r, s in zip(rows, scores, strict=True)
            ),
        )
    elif saved["kind"] == "news":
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
        book = CreditBook.load(args.credits) if args.credits else None
        if saved.get("credits") and book is None:
            raise SystemExit("this ranker was fitted on rewound credits: pass --credits")
        x, _, owner = rank_matrix(rows, {}, spans, book, people=saved.get("people", False))
        n = write_jsonl(args.out, ranked(rows, saved["model"].predict_proba(x)[:, 1], owner))
    print(f"wrote {n} rows to {args.out}")


# --- The no-news filters (NEU-3046) -------------------------------------------------------


def _filter_stories(args: argparse.Namespace) -> tuple[list[Story], dict[str, Any]]:
    haiku: dict[str, dict[str, Any]] = {}
    for path in args.types:
        haiku |= read_types(path)
    vectors = {r["url"]: r["vector"] for path in args.vectors for r in read_jsonl(path)}
    return build_stories(
        read_jsonl(args.fixture),
        read_jsonl(args.training),
        read_jsonl(args.archive),
        _labels(args.labels),
        haiku,
        vectors,
    )


def score_lines(scored: Sequence[Story], probs: np.ndarray, target: str) -> list[dict[str, Any]]:
    """The score file's lines (the file contract's filter scores): a `type` filter's carry the
    predicted type and the class probabilities too, which `average` reads."""
    scores = score_of(probs, target)
    kinds = predicted_types(probs) if target == "type" else None
    out = []
    for i, story in enumerate(scored):
        line: dict[str, Any] = {
            "url": story.url,
            "fold": story.fold,
            "score": round(float(scores[i]), 6),
        }
        if kinds is not None:
            line["type"] = kinds[i]
            line["probs"] = [round(float(p), 5) for p in probs[i]]
        out.append(line)
    return out


def average_lines(parts: Sequence[Sequence[dict[str, Any]]], target: str) -> list[dict[str, Any]]:
    by_url = [{r["url"]: r for r in part} for part in parts]
    out = []
    for line in parts[0]:
        rows = [b[line["url"]] for b in by_url]
        score = average([np.array([r["score"]]) for r in rows])[0]
        avg: dict[str, Any] = {
            "url": line["url"],
            "fold": line["fold"],
            "score": round(float(score), 6),
        }
        if target == "type":
            probs = average_probs([np.array([r["probs"]]) for r in rows])
            avg["type"] = predicted_types(probs)[0]
            avg["probs"] = [round(float(p), 5) for p in probs[0]]
        out.append(avg)
    return out


def type_report(
    stories: Sequence[Story],
    hand: Mapping[str, str | None],
    lines: Sequence[dict[str, Any]],
    after_link: bool = False,
) -> dict[str, Any]:
    """A type model's figures: on the training weeks against Haiku's types, on the fixture
    against the hand-labelled ones only. An `after-link` model never learns `not-film`, so its
    figures leave those stories out."""
    kind = {s.url: s.kind for s in stories}
    if after_link:
        lines = [r for r in lines if kind[r["url"]] != "not-film"]
    training = [r for r in lines if r["fold"] != FIXTURE]
    fixture = [r for r in lines if r["fold"] == FIXTURE]
    return {
        "training": type_metrics([kind[r["url"]] for r in training], [r["type"] for r in training]),
        "fixture": type_metrics(
            [hand.get(r["url"]) for r in fixture], [r["type"] for r in fixture]
        ),
    }


def cmd_types(args: argparse.Namespace) -> None:
    """Every requested filter's out-of-fold scores, resumable: a filter whose score file is
    there already is not trained again unless `--force`. Then `average` for each position and
    target whose three parts are there, and the report over every score file present."""
    stories, counts = _filter_stories(args)
    out = args.out_dir / "scores"
    for position in args.positions:
        for target in args.targets:
            for model in args.models:
                path = out / f"{filter_name(position, model, target)}.jsonl"
                if path.exists() and not args.force:
                    continue
                scored, probs = out_of_fold(stories, target, position, fitter(model, args.device))
                write_jsonl(path, score_lines(scored, probs, target))
                print(f"wrote {path}", file=sys.stderr)
    for position in POSITIONS:
        for target in TARGETS:
            parts = [out / f"{filter_name(position, m, target)}.jsonl" for m in BASE_MODELS]
            if all(p.exists() for p in parts):
                write_jsonl(
                    out / f"{filter_name(position, 'average', target)}.jsonl",
                    average_lines([read_jsonl(p) for p in parts], target),
                )
    hand = {r["url"]: hand_type(r["labels"]) for r in read_jsonl(args.fixture)}
    present = sorted(p.stem for p in out.glob("*.jsonl"))
    report = {
        "labels": counts,
        "stories": len(stories),
        "types": type_counts(stories),
        "filters": present,
        "type_models": {
            name: type_report(
                stories,
                hand,
                read_jsonl(out / f"{name}.jsonl"),
                after_link=name.startswith("after-link."),
            )
            for name in present
            if name.endswith(".type")
        },
        "tuned": {"base": TUNED_BASE, **TUNED},
    }
    _report(args.out_dir / "types.report.json", report)


def cmd_final(args: argparse.Namespace) -> None:
    """One filter fitted on every fold's stories and the archive (D-3046.9), saved to
    `<out-dir>/<filter>/` for `apply`: `filter.joblib`, and `tuned/` for a fine-tune."""
    position, model, target = args.filter.split(".")
    stories, _ = _filter_stories(args)
    train = [s for s in stories if s.trains(target, position)]
    y, classes = labels_for(train, target), classes_for(target)
    dest = args.out_dir / args.filter
    dest.mkdir(parents=True, exist_ok=True)
    fitted: dict[str, Any] = {}
    for part in BASE_MODELS if model == "average" else (model,):
        if part == "words":
            fitted["words"] = news_pipeline("words").fit([s.text for s in train], y)
        elif part == "embed":
            lr = LogisticRegression(C=4.0, class_weight="balanced", max_iter=4000)
            fitted["embed"] = lr.fit(np.array([s.vector for s in train]), y)
        else:
            tuned_fitter(args.device, save_to=dest / "tuned")(train, y, classes)
            fitted["tuned"] = "tuned"
    joblib.dump(
        {
            "kind": "story-filter",
            "filter": args.filter,
            "position": position,
            "model": model,
            "target": target,
            "classes": list(classes),
            "parts": fitted,
            "trained_on": len(train),
        },
        dest / "filter.joblib",
    )
    print(f"saved {args.filter} to {dest}, fitted on {len(train)} stories")


def apply_filter(
    saved: Mapping[str, Any], rows: Sequence[dict[str, Any]], directory: Path, device: str
) -> np.ndarray:
    """A saved filter's scores for new rows."""
    stories = [
        Story(url=r["url"], text=story_text(r), fold="apply", news=0, kind=None) for r in rows
    ]
    classes, target = saved["classes"], saved["target"]
    scores = []
    for part, model in saved["parts"].items():
        if part == "words":
            predict = sklearn_predictor(model, classes, lambda b: [s.text for s in b])
        elif part == "embed":
            encoded = hf_encoder("bge-small", device)([dupe_text(r) for r in rows])
            vectors = {s.url: v for s, v in zip(stories, encoded, strict=True)}
            predict = sklearn_predictor(
                model, classes, lambda b, v=vectors: np.array([v[s.url] for s in b])
            )
        else:
            predict = load_tuned(directory / model, device)
        scores.append(score_of(predict(stories), target))
    return scores[0] if len(scores) == 1 else average(scores)


def cmd_tagset(args: argparse.Namespace) -> None:
    """The rows every tagger is run on (D-3039.2): the fixture's `about` stories, or the
    training weeks' should-publish stories topped up with others drawn with a fixed seed to
    `--size`, the same stories for every tagger's CPU time and memory."""
    rows = read_jsonl(args.rows)
    labels = _labels(args.labels)
    if args.labels is None:
        kept = [r for r in rows if r["labels"]["relation"] == "about"]
    else:
        sp = [r for r in rows if should_publish(r, labels)]
        rest = [r for r in rows if not should_publish(r, labels) and r["candidates"]]
        kept = sp + random.Random(args.seed).sample(rest, max(0, args.size - len(sp)))
    n = write_jsonl(args.out, kept)
    print(f"wrote {n} rows to {args.out}")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="spike_ml", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    tag = sub.add_parser("tag")
    tag.add_argument("--tagger", choices=sorted(TAGGERS), required=True)
    tag.add_argument("--rows", type=Path, required=True)
    tag.add_argument("--out", type=Path, required=True)
    tag.add_argument("--model", help="a fine-tuned tagger's directory")
    tag.add_argument("--device", default="cpu", help="cpu (the timed runs), or mps on the host")
    match = sub.add_parser("match")
    match.add_argument("--spans", type=Path, required=True)
    match.add_argument("--rows", type=Path, required=True)
    match.add_argument("--out", type=Path, required=True)
    tagset = sub.add_parser("tagset")
    tagset.add_argument("--rows", type=Path, required=True)
    tagset.add_argument("--labels", type=Path, help="the training labels; none for the fixture")
    tagset.add_argument("--size", type=int, default=1000)
    tagset.add_argument("--seed", type=int, default=3039)
    tagset.add_argument("--out", type=Path, required=True)
    recall = sub.add_parser("recall")
    recall.add_argument("--rows", type=Path, required=True)
    recall.add_argument("--labels", type=Path)
    recall.add_argument("--tagged", type=Path, nargs="*", default=[])
    recall.add_argument("--ceiling", action="store_true", help="add the every-run-of-words row")
    recall.add_argument("--misses-out", type=Path, help="with --ceiling: the stories it misses")
    aug = sub.add_parser("augment")
    aug.add_argument("--rows", type=Path, required=True)
    aug.add_argument("--labels", type=Path, required=True)
    aug.add_argument("--people", type=Path, required=True)
    aug.add_argument("--credits", type=Path, required=True)
    aug.add_argument("--max-candidates", type=int, default=20)
    aug.add_argument("--out", type=Path, required=True)
    for name in ("news", "rank"):
        p = sub.add_parser(name)
        p.add_argument("--fixture", type=Path, required=True)
        p.add_argument("--training", type=Path, required=True)
        p.add_argument("--labels", type=Path, required=True)
        p.add_argument("--out-dir", type=Path, required=True)
        if name == "rank":
            p.add_argument("--spans-fixture", type=Path, required=True)
            p.add_argument("--spans-training", type=Path, required=True)
            p.add_argument("--credits", type=Path, help="credits rewound to each day (D-3039.1)")
            p.add_argument("--people", action="store_true", help="the new features (D-3039.6)")
            p.add_argument("--people-source", type=Path, help="add its films first (D-3039.8)")
            p.add_argument("--model", choices=("lr", "gbm"), default="lr")
            p.add_argument("--name", default="rank")
    people = sub.add_parser("people")
    people.add_argument("--rows", type=Path, required=True)
    people.add_argument("--credits", type=Path, required=True)
    people.add_argument("--min-score", type=float, default=1.0)
    people.add_argument("--top", type=int, default=5)
    people.add_argument("--out", type=Path, required=True)
    ft = sub.add_parser("finetune")
    ft.add_argument("--tagger", choices=sorted(t for t in TAGGERS if t not in ("spacy", "flair")))
    ft.add_argument("--history", type=Path, help="production's linked stories before them")
    ft.add_argument("--swap", action="store_true", help="add title-swapped copies (D-3039.14)")
    ft.add_argument("--catalog", type=Path, help="the swap's titles: spike-data/credits.jsonl")
    ft.add_argument("--fixture", type=Path, help="the swap never draws the fixture's films")
    ft.add_argument("--labels", type=Path, help="nor the training weeks' labelled films")
    ft.add_argument("--archive", type=Path, help="train on the archive instead (D-3039.16)")
    ft.add_argument("--archive-spans", type=Path, help="Haiku 5.5's titles for the archive")
    ft.add_argument("--rows", type=Path, help="NEU-3037's training-week examples: its rows")
    ft.add_argument("--training-labels", type=Path, help="… their labels")
    ft.add_argument("--haiku", type=Path, help="… and Haiku 5.5's title spans")
    ft.add_argument("--out-dir", type=Path, required=True)
    ft.add_argument("--name", help="the saved directory's name; default <tagger>-ft")
    ft.add_argument("--epochs", type=int, default=3)
    ft.add_argument("--device", default="cpu", help="cpu, or mps on the host (D-3031.15)")
    embed = sub.add_parser("embed")
    embed.add_argument("--encoder", choices=sorted(ENCODERS), required=True)
    embed.add_argument("--rows", type=Path, required=True)
    embed.add_argument("--out", type=Path, required=True)
    embed.add_argument("--device", default="cpu", help="cpu, as D-3045.3 fixes")
    for name in ("types", "final"):
        p = sub.add_parser(name)
        p.add_argument("--fixture", type=Path, required=True)
        p.add_argument("--training", type=Path, required=True)
        p.add_argument("--archive", type=Path, required=True)
        p.add_argument("--labels", type=Path, required=True, help="the training weeks' (Sonnet)")
        p.add_argument("--types", type=Path, nargs="+", required=True, help="Haiku's type files")
        p.add_argument("--vectors", type=Path, nargs="+", required=True, help="bge-small vectors")
        p.add_argument("--out-dir", type=Path, required=True)
        p.add_argument("--device", default="cpu", help="cpu, or mps on the host for `tuned`")
        if name == "types":
            p.add_argument("--models", nargs="+", choices=BASE_MODELS, default=list(BASE_MODELS))
            p.add_argument("--targets", nargs="+", choices=TARGETS, default=list(TARGETS))
            p.add_argument("--positions", nargs="+", choices=POSITIONS, default=list(POSITIONS))
            p.add_argument("--force", action="store_true", help="retrain filters already scored")
        else:
            names = [filter_name(q, m, t) for q in POSITIONS for m in MODELS for t in TARGETS]
            p.add_argument("--filter", choices=names, required=True)
    apply = sub.add_parser("apply")
    apply.add_argument("--model", type=Path, required=True)
    apply.add_argument("--rows", type=Path, required=True)
    apply.add_argument("--spans", type=Path)
    apply.add_argument("--credits", type=Path, help="credits rewound to each day (D-3039.1)")
    apply.add_argument("--out", type=Path, required=True)
    apply.add_argument("--device", default="cpu", help="a story filter's encoder: cpu or mps")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    if args.command == "tag":
        tagged, cost = tag_rows(read_jsonl(args.rows), args.tagger, args.model, args.device)
        n = write_jsonl(args.out, tagged)
        _report(args.out.with_name(args.out.name.removesuffix(".jsonl") + ".report.json"), cost)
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
        if args.ceiling:
            every = ceiling_spans(rows)
            ceiling = title_recall(rows, labels, every)
            report["ceiling"] = {**ceiling, "spans_per_story": None}
            if args.misses_out:
                n = write_jsonl(
                    args.misses_out, ({"url": u} for u in title_misses(rows, labels, every))
                )
                print(f"wrote {n} stories whose title is not in their text to {args.misses_out}")
        print(json.dumps(report, indent=2))
    elif args.command == "tagset":
        cmd_tagset(args)
    elif args.command == "news":
        cmd_news(args)
    elif args.command == "rank":
        cmd_rank(args)
    elif args.command == "finetune":
        cmd_finetune(args)
    elif args.command == "people":
        cmd_people(args)
    elif args.command == "augment":
        cmd_augment(args)
    elif args.command == "types":
        cmd_types(args)
    elif args.command == "final":
        cmd_final(args)
    elif args.command == "embed":
        rows = read_jsonl(args.rows)
        n = write_jsonl(args.out, embed_rows(rows, hf_encoder(args.encoder, args.device)))
        print(f"wrote {n} vectors to {args.out}")
    else:
        cmd_apply(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
