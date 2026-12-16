"""Filters for no-news stories ahead of the cluster call, with and without story types
(NEU-3046, `docs/specs/NEU-3046-story-type-classifier.md` D-3046.2 to D-3046.7).

**Labels** (D-3046.3). A story's news value is the fixture's hand label, else Sonnet 5.5's
(the training weeks' model labels), else Haiku 5.5's; a news value of null (not about a film)
is no. Its type is the fixture's hand-labelled one where it has one, else Haiku's. A story
whose type contradicts its news value is left out of the type models' training only.

**Two targets** (D-3046.4). `news` predicts the news value; its score is the probability of
yes. `type` predicts the story type; its score is one minus the summed probability of the
no-news types.

**Four models** (D-3046.5). `words`: TF-IDF over word unigrams and bigrams, and logistic
regression, today's recipe. `embed`: logistic regression on the bge-small vectors. `tuned`:
bge-small fine-tuned as a classifier. `average`: the mean of the three scores' log-odds.

**Two positions** (D-3046.6). `replace` trains on every labelled story; `after-link` on those
whose type is not `not-film`, since the link call has already turned those away.

**Folds** (D-3046.7). The four training weeks, and the fixture as one fold. Each is scored by
a model trained without it. The archive is in every fold's training and is never scored.
"""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import precision_recall_fscore_support

from spike_ml.contract import NEWS_TYPES, NO_NEWS_TYPES, STORY_TYPES, Row, hand_type, story_text
from spike_ml.learn import news_pipeline

TARGETS = ("news", "type")
MODELS = ("words", "embed", "tuned", "average")
BASE_MODELS = ("words", "embed", "tuned")
POSITIONS = ("replace", "after-link")
ARCHIVE = "archive"
FIXTURE = "fixture"
_EPS = 1e-6


def filter_name(position: str, model: str, target: str) -> str:
    return f"{position}.{model}.{target}"


@dataclass(frozen=True)
class Story:
    """One labelled story: its text, fold, news value and type."""

    url: str
    text: str
    fold: str
    news: int
    kind: str | None
    vector: tuple[float, ...] | None = None

    @property
    def contradictory(self) -> bool:
        return self.kind is not None and (self.kind in NEWS_TYPES) != bool(self.news)

    @property
    def scored(self) -> bool:
        return self.fold != ARCHIVE

    def trains(self, target: str, position: str) -> bool:
        if position == "after-link" and self.kind == "not-film":
            return False
        if target == "type":
            return self.kind is not None and not self.contradictory
        return True


def week_fold(day: str) -> str:
    year, week, _ = date.fromisoformat(day).isocalendar()
    return f"week-{year}-{week:02d}"


def build_stories(
    fixture: Sequence[Row],
    training: Sequence[Row],
    archive: Sequence[Row],
    sonnet: Mapping[str, Row],
    haiku: Mapping[str, Row],
    vectors: Mapping[str, Sequence[float]] | None = None,
) -> tuple[list[Story], dict[str, Any]]:
    """Every story with a news value, by D-3046.3's precedence, and the counts the doc gives:
    labels by source, types by source, and contradictions left out of the type models."""
    vectors = vectors or {}
    stories: list[Story] = []
    counts: dict[str, Counter[str]] = {
        "news_from": Counter(),
        "type_from": Counter(),
        "contradictory": Counter(),
        "unlabelled": Counter(),
    }
    sources = ((FIXTURE, fixture), ("training", training), (ARCHIVE, archive))
    for source, rows in sources:
        for row in rows:
            url = row["url"]
            news, news_from = _news_value(row, sonnet.get(url), haiku.get(url))
            if news is None:
                counts["unlabelled"][source] += 1
                continue
            kind = hand_type(row["labels"]) if "labels" in row else None
            type_from = "hand"
            if kind is None and url in haiku:
                kind, type_from = haiku[url]["type"], "haiku"
            fold = FIXTURE if source == FIXTURE else ARCHIVE if source == ARCHIVE else None
            vector = vectors.get(url)
            story = Story(
                url=url,
                text=story_text(row),
                fold=fold or week_fold(row["day"]),
                news=news,
                kind=kind,
                vector=tuple(vector) if vector is not None else None,
            )
            stories.append(story)
            counts["news_from"][f"{source}:{news_from}"] += 1
            if kind is not None:
                counts["type_from"][f"{source}:{type_from}"] += 1
            if story.contradictory:
                counts["contradictory"][source] += 1
    return stories, {k: dict(sorted(v.items())) for k, v in counts.items()}


def _news_value(
    row: Mapping[str, Any], sonnet: Mapping[str, Any] | None, haiku: Mapping[str, Any] | None
) -> tuple[int | None, str]:
    hand = row.get("labels")
    if hand and hand.get("relation") == "about" and hand.get("is_production_news") is not None:
        return int(bool(hand["is_production_news"])), "hand"
    if sonnet is not None and sonnet.get("production_news") is not None:
        return int(bool(sonnet["production_news"])), "sonnet"
    if haiku is not None:
        return int(haiku["production_news"] is True), "haiku"
    return None, "none"


def type_counts(stories: Sequence[Story]) -> dict[str, dict[str, int]]:
    """Stories per type, by source fold kind."""
    out: dict[str, Counter[str]] = {}
    for s in stories:
        source = s.fold if s.fold in (FIXTURE, ARCHIVE) else "training"
        out.setdefault(source, Counter())[s.kind or "none"] += 1
    return {k: dict(sorted(v.items())) for k, v in out.items()}


# --- Models -------------------------------------------------------------------------------

# A fitter takes the training stories and their class labels and returns a predictor: the
# stories to score in, one row of class probabilities per story out, columns in `classes`.
Predictor = Callable[[Sequence[Story]], np.ndarray]
Fitter = Callable[[Sequence[Story], Sequence[str], Sequence[str]], Predictor]


def fit_words(stories: Sequence[Story], y: Sequence[str], classes: Sequence[str]) -> Predictor:
    pipe = news_pipeline("words").fit([s.text for s in stories], list(y))
    return sklearn_predictor(pipe, classes, lambda batch: [s.text for s in batch])


def fit_embed(stories: Sequence[Story], y: Sequence[str], classes: Sequence[str]) -> Predictor:
    def matrix(batch: Sequence[Story]) -> np.ndarray:
        if any(s.vector is None for s in batch):
            raise ValueError("`embed` needs every story's vector")
        return np.array([s.vector for s in batch])

    model = LogisticRegression(C=4.0, class_weight="balanced", max_iter=4000)
    model.fit(matrix(stories), list(y))
    return sklearn_predictor(model, classes, matrix)


def sklearn_predictor(model: Any, classes: Sequence[str], features: Callable) -> Predictor:
    order = [list(model.classes_).index(c) if c in model.classes_ else None for c in classes]

    def predict(batch: Sequence[Story]) -> np.ndarray:
        probs = model.predict_proba(features(batch))
        out = np.zeros((len(batch), len(classes)))
        for j, i in enumerate(order):
            if i is not None:
                out[:, j] = probs[:, i]
        return out

    return predict


def labels_for(stories: Sequence[Story], target: str) -> list[str]:
    if target == "news":
        return ["yes" if s.news else "no" for s in stories]
    return [s.kind or "" for s in stories]


def classes_for(target: str) -> tuple[str, ...]:
    return ("no", "yes") if target == "news" else STORY_TYPES


def score_of(probs: np.ndarray, target: str) -> np.ndarray:
    """The filter's score: P(yes) for `news`, one minus the no-news types' summed probability
    for `type`."""
    classes = classes_for(target)
    if target == "news":
        return probs[:, classes.index("yes")]
    no_news = [classes.index(t) for t in NO_NEWS_TYPES]
    return 1.0 - probs[:, no_news].sum(axis=1)


def out_of_fold(
    stories: Sequence[Story], target: str, position: str, fit: Fitter
) -> tuple[list[Story], np.ndarray]:
    """Every scored story's class probabilities, each from a model trained without its fold.
    The archive trains in every fold."""
    classes = classes_for(target)
    scored = [s for s in stories if s.scored]
    folds = sorted({s.fold for s in scored})
    probs = np.zeros((len(scored), len(classes)))
    for fold in folds:
        train = [s for s in stories if s.fold != fold and s.trains(target, position)]
        predict = fit(train, labels_for(train, target), classes)
        idx = [i for i, s in enumerate(scored) if s.fold == fold]
        probs[idx] = predict([scored[i] for i in idx])
    return scored, probs


def log_odds(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, _EPS, 1 - _EPS)
    return np.log(p / (1 - p))


def average(scores: Sequence[np.ndarray]) -> np.ndarray:
    """D-3046.5's `average`: the mean of the scores' log-odds, back as a probability."""
    mean = np.mean([log_odds(s) for s in scores], axis=0)
    return 1.0 / (1.0 + np.exp(-mean))


def average_probs(probs: Sequence[np.ndarray]) -> np.ndarray:
    """The `average` model's class probabilities, for its predicted type: the geometric mean
    of the three, renormalised."""
    logs = np.mean([np.log(np.clip(p, _EPS, 1.0)) for p in probs], axis=0)
    out = np.exp(logs)
    return out / out.sum(axis=1, keepdims=True)


# --- Type metrics -------------------------------------------------------------------------


def type_metrics(truth: Sequence[str | None], predicted: Sequence[str]) -> dict[str, Any] | None:
    """Macro F1, and precision and recall per type, over the stories with a true type. The
    macro average is over the types the truth holds."""
    pairs = [(t, p) for t, p in zip(truth, predicted, strict=True) if t]
    if not pairs:
        return None
    y_true, y_pred = [t for t, _ in pairs], [p for _, p in pairs]
    present = sorted(set(y_true))
    p, r, f, n = precision_recall_fscore_support(
        y_true, y_pred, labels=present, average=None, zero_division=0.0
    )
    return {
        "stories": len(pairs),
        "accuracy": round(sum(t == q for t, q in pairs) / len(pairs), 4),
        "macro_f1": round(float(np.mean(f)), 4),
        "per_type": {
            t: {"precision": round(float(a), 4), "recall": round(float(b), 4), "n": int(c)}
            for t, a, b, c in zip(present, p, r, n, strict=True)
        },
    }


def predicted_types(probs: np.ndarray) -> list[str]:
    return [STORY_TYPES[i] for i in probs.argmax(axis=1)]


# --- The fine-tune ------------------------------------------------------------------------

TUNED_BASE = "BAAI/bge-small-en-v1.5"
TUNED = {"epochs": 3, "learning_rate": 2e-5, "batch": 32, "max_length": 256, "seed": 0}


def balanced_weights(y: Sequence[int], n_classes: int) -> list[float]:
    """scikit-learn's `balanced` class weights, n / (k * n_c), over the classes present; an
    absent class weighs 0."""
    counts = Counter(y)
    k = len(counts)
    return [len(y) / (k * counts[c]) if counts[c] else 0.0 for c in range(n_classes)]


def tuned_fitter(device: str = "cpu", base: str = TUNED_BASE, save_to: Any = None) -> Fitter:
    """D-3046.5's `tuned`: bge-small fine-tuned as a sequence classifier, 3 epochs, learning
    rate 2e-5, batch 32, 256 tokens, balanced class weights, seed 0. With `save_to`, the
    fitted model is saved there."""

    def fit(stories: Sequence[Story], y: Sequence[str], classes: Sequence[str]) -> Predictor:
        import torch
        from transformers import (
            AutoModelForSequenceClassification,
            AutoTokenizer,
            DataCollatorWithPadding,
            Trainer,
            TrainingArguments,
            set_seed,
        )

        set_seed(TUNED["seed"])
        index = {c: i for i, c in enumerate(classes)}
        ids = [index[label] for label in y]
        tokenizer = AutoTokenizer.from_pretrained(base)
        model = AutoModelForSequenceClassification.from_pretrained(
            base,
            num_labels=len(classes),
            id2label=dict(enumerate(classes)),
            label2id=index,
        )
        weights = torch.tensor(balanced_weights(ids, len(classes)), dtype=torch.float32)

        class Weighted(Trainer):
            def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
                labels = inputs.pop("labels")
                outputs = model(**inputs)
                loss = torch.nn.functional.cross_entropy(
                    outputs.logits, labels, weight=weights.to(outputs.logits.device)
                )
                return (loss, outputs) if return_outputs else loss

        encoded = [
            {**tokenizer(s.text, truncation=True, max_length=TUNED["max_length"]), "labels": i}
            for s, i in zip(stories, ids, strict=True)
        ]
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as scratch:
            args = TrainingArguments(
                output_dir=scratch,
                num_train_epochs=TUNED["epochs"],
                learning_rate=TUNED["learning_rate"],
                per_device_train_batch_size=TUNED["batch"],
                seed=TUNED["seed"],
                save_strategy="no",
                report_to=[],
                use_cpu=device == "cpu",
                dataloader_num_workers=0,
                logging_steps=200,
            )
            trainer = Weighted(
                model=model,
                args=args,
                train_dataset=encoded,
                data_collator=DataCollatorWithPadding(tokenizer),
            )
            trainer.train()
        if save_to is not None:
            trainer.save_model(str(save_to))
            tokenizer.save_pretrained(str(save_to))
        return tuned_predictor(model, tokenizer, device)

    return fit


def tuned_predictor(model: Any, tokenizer: Any, device: str, batch: int = 128) -> Predictor:
    import torch

    model = model.to(device).eval()

    def predict(stories: Sequence[Story]) -> np.ndarray:
        out = []
        for i in range(0, len(stories), batch):
            enc = tokenizer(
                [s.text for s in stories[i : i + batch]],
                padding=True,
                truncation=True,
                max_length=TUNED["max_length"],
                return_tensors="pt",
            ).to(device)
            with torch.no_grad():
                out.append(torch.softmax(model(**enc).logits, dim=-1).cpu().numpy())
        return np.concatenate(out) if out else np.zeros((0, model.config.num_labels))

    return predict


def load_tuned(path: Any, device: str = "cpu") -> Predictor:
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(str(path))
    model = AutoModelForSequenceClassification.from_pretrained(str(path))
    return tuned_predictor(model, tokenizer, device)


def fitter(model: str, device: str = "cpu") -> Fitter:
    if model == "words":
        return fit_words
    if model == "embed":
        return fit_embed
    if model == "tuned":
        return tuned_fitter(device)
    raise ValueError(f"no fitter for {model}")
