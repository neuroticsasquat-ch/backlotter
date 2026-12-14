"""What `/score` computes for a link batch (NEU-3047, spec D-3047.2, D-3047.7).

Per story, in the harness's order: the news-value classifier's score, and a classifier
rejection under the manifest's cut-off; then, only for the stories the classifier keeps, the
tagger's spans and the ranker's order of the story's candidates, cut to the manifest's k.

The feature code is `spike_ml`'s, imported and never copied: what is served is what was
trained. The parity command (`python -m ml_serve parity`) calls `Scorer.score` with the frozen
spans given as input, which only it may do; the endpoint always tags.
"""

import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from ml_serve.manifest import Manifest, verify
from spike_ml.contract import Row, match_spans, story_text
from spike_ml.learn import rank_matrix, ranked
from spike_ml.people import CreditBook

Spanner = Callable[[Sequence[str]], Iterator[list[str]]]
TaggerLoader = Callable[[str, str, float], Spanner]


class BadRequest(ValueError):
    """A request the service cannot score: named in the 400 it answers with."""


@dataclass(frozen=True)
class StoryScore:
    """One story's answer. `film_ids` and `scores` are the ranker's whole order: the endpoint
    cuts them to k, the parity command compares all of it."""

    id: str
    news_score: float
    rejected: bool
    spans: list[str]
    film_ids: list[str]
    scores: list[float]

    def answer(self, k: int) -> dict[str, Any]:
        return {
            "id": self.id,
            "news_score": self.news_score,
            "rejected": self.rejected,
            "spans": self.spans,
            "film_ids": self.film_ids[:k],
            "scores": self.scores[:k],
        }


def _gliner_loader(path: str, label: str, threshold: float) -> Spanner:
    from spike_ml.tag import gliner_spanner

    return gliner_spanner(path, labels=[label], threshold=threshold)


class Scorer:
    """The three loaded models and the manifest's parameters."""

    def __init__(
        self,
        manifest: Manifest,
        *,
        news: Any,
        ranker: Mapping[str, Any],
        tagger: Spanner,
        load_seconds: float = 0.0,
    ):
        if ranker.get("credits") is False:
            raise ValueError("the served ranker reads credits: it must be fitted with --credits")
        self.manifest = manifest
        self.news = news
        self.ranker = ranker
        self.tagger = tagger
        self.load_seconds = load_seconds

    @classmethod
    def load(
        cls, manifest: Manifest, root: Path, *, tagger_loader: TaggerLoader = _gliner_loader
    ) -> "Scorer":
        """Verify every file against the manifest, then load the three models. Raises
        `ManifestError` before loading anything when a file is wrong."""
        t0 = time.perf_counter()
        verify(manifest, root)
        news = joblib.load(manifest.news.file(root))
        ranker = joblib.load(manifest.ranker.file(root))
        if news.get("kind") != "news" or ranker.get("kind") != "rank":
            raise ValueError("the manifest's news or ranker file is not the model it names")
        tagger = tagger_loader(str(manifest.tagger.path(root)), manifest.label, manifest.threshold)
        return cls(
            manifest,
            news=news["pipeline"],
            ranker=ranker,
            tagger=tagger,
            load_seconds=round(time.perf_counter() - t0, 1),
        )

    def score(
        self,
        day: str,
        stories: Sequence[Row],
        *,
        spans: Mapping[str, Sequence[str]] | None = None,
        rank_all: bool = False,
    ) -> list[StoryScore]:
        """Score a batch of story rows judged on `day`.

        `spans` replaces the tagger with the frozen spans, by story id, and `rank_all` ranks
        the classifier's rejections too: both for the parity command only."""
        rows = [_row(day, s) for s in stories]
        if not rows:
            return []
        # Rounded as the spike's score files were, so a story at the cut-off is judged as the
        # hold-out judged it.
        news = [
            round(float(s), 6) for s in self.news.predict_proba([story_text(r) for r in rows])[:, 1]
        ]
        cutoff = self.manifest.cutoff
        kept = [r for r, s in zip(rows, news, strict=True) if rank_all or s >= cutoff]
        if spans is None:
            found = list(self.tagger([story_text(r) for r in kept])) if kept else []
        else:
            found = [list(spans.get(r["url"], ())) for r in kept]
        matched = {
            r["url"]: match_spans(sp, r["candidates"]) for r, sp in zip(kept, found, strict=True)
        }
        orders = {o["url"]: o for o in self._rank(day, kept, matched)}
        out = []
        for row, score in zip(rows, news, strict=True):
            order = orders.get(row["url"], {"film_ids": [], "scores": []})
            out.append(
                StoryScore(
                    id=row["url"],
                    news_score=score,
                    rejected=score < cutoff,
                    spans=list(matched.get(row["url"], {}).get("spans", [])),
                    film_ids=list(order["film_ids"]),
                    scores=list(order["scores"]),
                )
            )
        return out

    def _rank(self, day: str, rows: Sequence[Row], matched: Mapping[str, Row]) -> list[Row]:
        if not rows:
            return []
        book = CreditBook(_credit_rows(day, rows))
        x, _, owner = rank_matrix(
            rows, {}, matched, book, people=bool(self.ranker.get("people", False))
        )
        proba = self.ranker["model"].predict_proba(x)[:, 1] if len(x) else np.zeros(0)
        return ranked(rows, proba, owner)


def _row(day: str, story: Mapping[str, Any]) -> Row:
    """A request story as `spike_ml`'s functions read it: the id stands for the URL they key
    on, and every story is judged on the batch's day."""
    try:
        candidates = list(story["candidates"])
        row = {
            "url": str(story["id"]),
            "day": day,
            "title": str(story["title"]),
            "dek": str(story.get("dek") or ""),
            "candidates": candidates,
        }
        for c in candidates:
            missing = [key for key in ("film_id", "n", "title") if key not in c]
            if missing:
                raise BadRequest(f"a candidate of story {row['url']} is missing {missing}")
    except (KeyError, TypeError) as e:
        raise BadRequest(f"a story is missing {e}") from e
    if not candidates:
        # A zero-candidate story is rejected by the app before any step (ADR-0009).
        raise BadRequest(f"story {row['url']} has no candidates")
    return row


def _credit_rows(day: str, rows: Iterable[Row]) -> list[Row]:
    """Each candidate's credit state as `CreditBook` reads it: `spike_export.py credits`'s
    shape, for the batch's day. A candidate sent with no `credits` has no state, and reads
    as the spike read a film with no row for the day."""
    out: dict[str, Row] = {}
    for row in rows:
        for c in row["candidates"]:
            credits = c.get("credits")
            if credits is None or c["film_id"] in out:
                continue
            out[c["film_id"]] = {
                "film_id": c["film_id"],
                "days": [day],
                "cast": list(credits.get("cast") or []),
                "crew": list(credits.get("crew") or []),
                "companies": list(credits.get("companies") or []),
                "collection": credits.get("collection", c.get("collection")),
            }
    return list(out.values())
