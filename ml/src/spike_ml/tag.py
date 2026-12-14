"""Film-title taggers and their title recall (NEU-3037, spec D-3031.7, D-3031.8).

Two taggers run as they ship: GLiNER, asked zero-shot for film titles, and spaCy's
`en_core_web_trf`, whose `WORK_OF_ART` entities are its film titles. Haiku 5.5's extraction is
the ceiling; it is a model call, so `scripts/spike_label.py titles` makes it and this module
only matches its spans.

**Title recall**: of the stories about a tracked film, the share where a tagged span names
that film's title or an alternative title (`contract.span_matches`). Spans per story is
reported beside it, since a tagger that tags everything has perfect recall.
"""

import statistics
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from spike_ml.contract import (
    Row,
    film_titles,
    labelled_film,
    match_spans,
    normalize,
    span_matches,
    story_text,
)

GLINER_MODEL = "urchade/gliner_medium-v2.1"
GLINER_LABELS = ["film title"]
GLINER_THRESHOLD = 0.5
SPACY_MODEL = "en_core_web_trf"
SPACY_LABEL = "WORK_OF_ART"


def gliner_spans(
    texts: Sequence[str], model_name: str = GLINER_MODEL, batch: int = 16
) -> Iterator[list[str]]:
    from gliner import GLiNER

    model = GLiNER.from_pretrained(model_name)
    for i in range(0, len(texts), batch):
        chunk = list(texts[i : i + batch])
        if hasattr(model, "inference"):
            found = model.inference(chunk, GLINER_LABELS, threshold=GLINER_THRESHOLD)
        else:
            found = model.batch_predict_entities(chunk, GLINER_LABELS, threshold=GLINER_THRESHOLD)
        for entities in found:
            yield _unique(e["text"] for e in entities)


def spacy_spans(texts: Sequence[str]) -> Iterator[list[str]]:
    import spacy

    nlp = spacy.load(SPACY_MODEL)
    for doc in nlp.pipe(texts, batch_size=32):
        yield _unique(ent.text for ent in doc.ents if ent.label_ == SPACY_LABEL)


def _unique(spans: Any) -> list[str]:
    seen: dict[str, str] = {}
    for s in spans:
        s = str(s).strip().strip("'\"‘’“”")
        if s and normalize(s) not in seen:
            seen[normalize(s)] = s
    return list(seen.values())


def tag_rows(rows: Sequence[Row], tagger: str, model: str | None = None) -> list[Row]:
    """`model` is a fine-tuned GLiNER's directory, in place of the shipped one."""
    texts = [story_text(r) for r in rows]
    if tagger == "gliner":
        found = gliner_spans(texts, model or GLINER_MODEL)
    else:
        found = spacy_spans(texts)
    return [
        {"url": r["url"], **match_spans(spans, r["candidates"])}
        for r, spans in zip(rows, found, strict=True)
    ]


def match_rows(rows: Sequence[Row], spans: Mapping[str, Sequence[str]]) -> list[Row]:
    """Spans another tagger wrote (Haiku's), matched to each story's candidates."""
    return [
        {"url": r["url"], **match_spans(spans[r["url"]], r["candidates"])}
        for r in rows
        if r["url"] in spans
    ]


def title_recall(
    rows: Sequence[Row], labels: Mapping[str, Row], tagged: Mapping[str, Row]
) -> dict[str, Any]:
    """Title recall over the stories labelled about a candidate film: the fixture's `about`
    rows, or the training weeks' should-publish stories. A story whose film retrieval did
    not offer has no titles to match and is counted apart."""
    population = hit = untagged = not_offered = 0
    spans_per_story: list[int] = []
    for row in rows:
        if "labels" not in row:
            label = labels.get(row["url"])
            if not (label and label["should_publish"]):
                continue
        elif row["labels"]["relation"] != "about":
            continue
        film_id = labelled_film(row, labels)
        film = next((c for c in row["candidates"] if c["film_id"] == film_id), None)
        if film is None:
            not_offered += 1
            continue
        population += 1
        tags = tagged.get(row["url"])
        if tags is None:
            untagged += 1
            continue
        spans_per_story.append(len(tags["spans"]))
        titles = film_titles(film)
        if any(span_matches(normalize(s), t) for s in tags["spans"] for t in titles):
            hit += 1
    return {
        "stories": population,
        "title_recall": round(hit / population, 4) if population else None,
        "spans_per_story": round(statistics.mean(spans_per_story), 2) if spans_per_story else None,
        "untagged": untagged,
        "film_not_offered": not_offered,
    }
