"""The news-value classifier and the candidate ranker (NEU-3037, spec D-3031.9, D-3031.10).

Both learn from the fixture's hand labels and the training weeks' model labels, and both are
scored **out of fold**: every story's score comes from a model that never saw it. The folds
are the four training weeks and five fixed slices of the fixture, so a week is never scored by
a model trained on that week. The model fitted on everything is saved for the hold-out reading
(NEU-3038), which applies it unchanged.

**News-value classifier.** Headline and dek in, a should-publish score out. As a rejecter its
cut-off is the most aggressive one that keeps at least 0.99 of should-publish stories on the
fixture and, separately, on the training weeks: the lower of the two. TF-IDF over words and
logistic regression first; word and character n-grams together are kept only if they reject
more not-should-publish training stories at that bar.

**Candidate ranker.** Re-orders a story's candidates by the chance each is the film it is
about, from the retrieval score and rank, whether a tagged span names the film, and whether
the film's title, people, collection or year appear in the story. Its cut is the smallest top
k that keeps at least 0.99 of should-publish stories' films, on both populations.
"""

import hashlib
import math
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import FeatureUnion, Pipeline

from spike_ml.contract import Row, film_titles, labelled_film, normalize, should_publish, story_text
from spike_ml.people import CreditBook, FilmState, credit_features, story_tokens, unique_surnames

KEEP = 0.99
FIXTURE_FOLDS = 5


def fold_of(row: Mapping[str, Any]) -> str:
    """Training rows fold by ISO week of their replay day; fixture rows by a hash of the URL."""
    if "labels" in row:
        h = int(hashlib.md5(row["url"].encode()).hexdigest(), 16)
        return f"fixture-{h % FIXTURE_FOLDS}"
    year, week, _ = date.fromisoformat(row["day"]).isocalendar()
    return f"week-{year}-{week:02d}"


def cutoff(scores: np.ndarray, positive: np.ndarray, keep: float = KEEP) -> float:
    """The highest threshold under which at least `keep` of the positives score at or above
    it."""
    pos = np.sort(scores[positive])
    if not len(pos):
        return 0.0
    return float(pos[int(math.floor((1 - keep) * len(pos)))])


# --- The news-value classifier ---------------------------------------------------------


def news_pipeline(variant: str) -> Pipeline:
    words = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, lowercase=True)
    if variant == "words":
        features: Any = words
    else:
        chars = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True)
        features = FeatureUnion([("words", words), ("chars", chars)])
    model = LogisticRegression(C=4.0, class_weight="balanced", max_iter=4000)
    return Pipeline([("features", features), ("model", model)])


def news_out_of_fold(rows: Sequence[Row], y: np.ndarray, variant: str) -> np.ndarray:
    texts = np.array([story_text(r) for r in rows], dtype=object)
    folds = np.array([fold_of(r) for r in rows])
    scores = np.zeros(len(rows))
    for fold in sorted(set(folds)):
        test = folds == fold
        pipe = news_pipeline(variant).fit(texts[~test], y[~test])
        scores[test] = pipe.predict_proba(texts[test])[:, 1]
    return scores


def news_report(
    rows: Sequence[Row], y: np.ndarray, scores: np.ndarray, rule_undecided: np.ndarray
) -> dict[str, Any]:
    fixture = np.array(["labels" in r for r in rows])
    t_fixture = cutoff(scores[fixture], y[fixture].astype(bool))
    t_training = cutoff(scores[~fixture], y[~fixture].astype(bool))
    threshold = min(t_fixture, t_training)
    out: dict[str, Any] = {"cutoff": round(threshold, 6)}
    for name, part in (("fixture", fixture), ("training", ~fixture)):
        sp = part & (y == 1)
        neg = part & (y == 0)
        out[name] = {
            "stories": int(part.sum()),
            "should_publish": int(sp.sum()),
            "auc": round(float(roc_auc_score(y[part], scores[part])), 4),
            "own_cutoff": round(t_fixture if name == "fixture" else t_training, 6),
            "survival": round(float((scores[sp] >= threshold).mean()), 4),
            "rejects_of_not_should_publish": round(float((scores[neg] < threshold).mean()), 4),
            "rejects_of_all": round(float((scores[part] < threshold).mean()), 4),
        }
    # Behind the reject rule, what the classifier still takes from the model's queue.
    behind = ~fixture & rule_undecided
    out["training"]["rejects_behind_the_rule"] = round(
        float((scores[behind] < threshold).mean()), 4
    )
    return out


# --- The candidate ranker --------------------------------------------------------------


def _contains(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


RANK_FEATURES = (
    "retrieval_score",
    "inverse_rank",
    "top_3",
    "log_candidates",
    "span_names_it",
    "title_in_headline",
    "title_in_dek",
    "title_words_named",
    "person_named",
    "collection_named",
    "year_named",
    "placeholder",
)


def candidate_features(
    row: Mapping[str, Any],
    candidate: Mapping[str, Any],
    matched: frozenset[str],
    state: FilmState | None = None,
) -> list[float]:
    """NEU-3037's 12 features. With `state`, the film's credits rewound to the story's day
    (NEU-3039, D-3039.1) stand in for the cast and director the export carried."""
    head = normalize(row["title"])
    dek = normalize(row.get("dek") or "")
    text = f"{head} {dek}"
    titles = film_titles(candidate)
    cast = state.shown_cast if state is not None else (candidate.get("cast") or [])
    director = state.director if state is not None else candidate.get("director")
    people = [normalize(p) for p in cast[:5]]
    if director:
        people += [normalize(d) for d in str(director).split(",")]
    collection = normalize(candidate.get("collection") or "")
    if collection.endswith(" collection"):
        collection = collection.removesuffix(" collection")
    n = candidate["n"]
    return [
        float(candidate.get("score") or 0.0),
        1.0 / n,
        float(n <= 3),
        math.log(len(row["candidates"])),
        float(candidate["film_id"] in matched),
        float(any(_contains(head, t) for t in titles)),
        float(any(_contains(dek, t) for t in titles)),
        float(max((len(t.split()) for t in titles if _contains(text, t)), default=0)),
        float(any(_contains(text, p) for p in people if len(p) > 3)),
        float(_contains(text, collection) if len(collection) > 3 else 0.0),
        float(bool(candidate.get("year")) and str(candidate["year"]) in text),
        float(titles[0].startswith("untitled") if titles else 0.0),
    ]


def rank_matrix(
    rows: Sequence[Row],
    labels: Mapping[str, Row],
    spans: Mapping[str, Row],
    book: CreditBook | None = None,
    *,
    people: bool = False,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One line per (story, candidate): features, whether it is the labelled film, and the
    story's index. With `book`, credits are read rewound to each story's day; with `people`
    too, the TMDB people, company and franchise features follow NEU-3037's (D-3039.6)."""
    if people and book is None:
        raise ValueError("the people features read credits: pass `book`")
    x: list[list[float]] = []
    y: list[int] = []
    owner: list[int] = []
    for i, row in enumerate(rows):
        film = labelled_film(row, labels)
        matched = frozenset(spans.get(row["url"], {}).get("matched_film_ids", ()))
        states = [
            book.state(c["film_id"], row["day"]) if book is not None else None
            for c in row["candidates"]
        ]
        if people:
            text, tokens = story_tokens(row)
            surnames = unique_surnames(s for s in states if s is not None)
        for c, state in zip(row["candidates"], states, strict=True):
            features = candidate_features(row, c, matched, state)
            if people:
                features += credit_features(text, tokens, state, surnames, film_titles(c))
            x.append(features)
            y.append(int(c["film_id"] == film))
            owner.append(i)
    return np.array(x), np.array(y), np.array(owner)


def rank_model(kind: str = "lr") -> Any:
    """The ranker: NEU-3037's logistic regression, or, only where it does not lift recall at
    1 with the new features, gradient-boosted trees (D-3039.6)."""
    if kind == "gbm":
        return HistGradientBoostingClassifier(class_weight="balanced", random_state=0)
    return LogisticRegression(class_weight="balanced", max_iter=4000)


def rank_out_of_fold(
    rows: Sequence[Row], x: np.ndarray, y: np.ndarray, owner: np.ndarray, kind: str = "lr"
) -> np.ndarray:
    folds = np.array([fold_of(rows[i]) for i in owner])
    scores = np.zeros(len(y))
    for fold in sorted(set(folds)):
        test = folds == fold
        model = rank_model(kind).fit(x[~test], y[~test])
        scores[test] = model.predict_proba(x[test])[:, 1]
    return scores


def ranked(rows: Sequence[Row], scores: np.ndarray, owner: np.ndarray) -> list[Row]:
    by_story: dict[int, list[tuple[float, int, str]]] = {}
    pos = 0
    for i, row in enumerate(rows):
        for c in row["candidates"]:
            assert owner[pos] == i
            by_story.setdefault(i, []).append((float(scores[pos]), c["n"], c["film_id"]))
            pos += 1
    out = []
    for i, row in enumerate(rows):
        order = sorted(by_story.get(i, []), key=lambda t: (-t[0], t[1]))
        out.append(
            {
                "url": row["url"],
                "film_ids": [f for _, _, f in order],
                "scores": [round(s, 5) for s, _, _ in order],
            }
        )
    return out


def recall_at(
    rows: Sequence[Row], labels: Mapping[str, Row], orders: Mapping[str, Sequence[str]], k: int
) -> tuple[int, int]:
    """Of should-publish stories whose film was offered, how many keep it in the top k."""
    kept = total = 0
    for row in rows:
        if not should_publish(row, labels):
            continue
        film = labelled_film(row, labels)
        order = orders[row["url"]]
        if film not in order:
            continue
        total += 1
        kept += film in order[:k]
    return kept, total


def rank_report(
    rows: Sequence[Row], labels: Mapping[str, Row], ranks: Sequence[Row]
) -> dict[str, Any]:
    by_rank = {r["url"]: r["film_ids"] for r in ranks}
    by_retrieval = {r["url"]: [c["film_id"] for c in r["candidates"]] for r in rows}
    out: dict[str, Any] = {}
    ks = (1, 2, 3, 5, 8, 10, 15, 20)
    chosen = {}
    for name, part in (
        ("fixture", [r for r in rows if "labels" in r]),
        ("training", [r for r in rows if "labels" not in r]),
    ):
        table = {}
        for k in ks:
            kept_r, total = recall_at(part, labels, by_rank, k)
            kept_q, _ = recall_at(part, labels, by_retrieval, k)
            table[k] = {"ranker": round(kept_r / total, 4), "retrieval": round(kept_q / total, 4)}
        out[name] = {"should_publish_offered": total, "recall_at_k": table}
        chosen[name] = min((k for k in ks if table[k]["ranker"] >= KEEP), default=None)
    ks_ok = [k for k in chosen.values() if k is not None]
    out["k"] = max(ks_ok) if len(ks_ok) == len(chosen) else None
    out["k_by_population"] = chosen
    return out
