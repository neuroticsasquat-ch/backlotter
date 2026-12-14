"""Film-title taggers and their title recall (NEU-3037, spec D-3031.7, D-3031.8; NEU-3039,
spec D-3039.2).

NER models, each asked for film titles and run as they ship or from a fine-tuned directory
(`--model`): the GLiNER family (GLiNER medium, large, multi, news-tuned, and a ModernBERT
bi-encoder), NuNER Zero, spaCy's `en_core_web_trf` and Flair's OntoNotes large, whose
`WORK_OF_ART` entities are their film titles, and a DeBERTa token classifier, which ships
untrained and so runs only fine-tuned. Haiku 5.5's extraction is the ceiling NEU-3037
measured; it is a model call, so `scripts/spike_label.py titles` makes it and this module only
matches its spans.

**Title recall**: of the stories about a tracked film, the share where a tagged span names
that film's title or an alternative title (`contract.span_matches`). Spans per story is
reported beside it, since a tagger that tags everything has perfect recall. **The ceiling**
(D-3039.14) is that tagger: every run of words in the text, so the share of stories whose
title is in the text at all.
"""

import resource
import statistics
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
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
FLAIR_MODEL = "flair/ner-english-ontonotes-large"
DEBERTA_MODEL = "microsoft/deberta-v3-base"

# Each tagger's family and the checkpoint it ships as (D-3039.2). `deberta` ships untrained:
# its checkpoint is the encoder the token classifier is fine-tuned from.
TAGGERS: dict[str, tuple[str, str]] = {
    "gliner": ("gliner", GLINER_MODEL),
    "gliner-large": ("gliner", "urchade/gliner_large-v2.1"),
    "gliner-multi": ("gliner", "urchade/gliner_multi-v2.1"),
    "gliner-news": ("gliner", "EmergentMethods/gliner_medium_news-v2.1"),
    "gliner-modern": ("gliner", "knowledgator/modern-gliner-bi-large-v1.0"),
    "nuner": ("nuner", "numind/NuNER_Zero"),
    "spacy": ("spacy", SPACY_MODEL),
    "flair": ("flair", FLAIR_MODEL),
    "deberta": ("token", DEBERTA_MODEL),
}

Spanner = Callable[[Sequence[str]], Iterator[list[str]]]


def load_tagger(tagger: str, model: str | None = None, device: str = "cpu") -> Spanner:
    """Load a tagger, and return what tags a list of texts with it. Loading is apart from
    tagging so the two can be timed apart."""
    family, shipped = TAGGERS[tagger]
    name = model or shipped
    if family in ("gliner", "nuner"):
        return _gliner(name, merge=family == "nuner", device=device)
    if family == "spacy":
        return _spacy()
    if family == "flair":
        return _flair(name, device)
    if model is None:
        raise SystemExit("the DeBERTa tagger runs only fine-tuned: pass --model <directory>")
    return _token(name, device)


def _gliner(name: str, *, merge: bool, device: str, batch: int = 16) -> Spanner:
    return gliner_spanner(name, merge=merge, device=device, batch=batch)


def gliner_spanner(
    name: str,
    *,
    merge: bool = False,
    device: str = "cpu",
    batch: int = 16,
    labels: Sequence[str] = tuple(GLINER_LABELS),
    threshold: float = GLINER_THRESHOLD,
) -> Spanner:
    """A GLiNER-family tagger asked for `labels` at `threshold`. The inference service
    (`ml_serve`, NEU-3047) loads its tagger through this, with the manifest's label and
    threshold, so what is served tags as the spike's runs did."""
    from gliner import GLiNER

    model = GLiNER.from_pretrained(name).to(device)
    model.eval()
    asked = list(labels)

    def spans(texts: Sequence[str]) -> Iterator[list[str]]:
        for i in range(0, len(texts), batch):
            chunk = list(texts[i : i + batch])
            if hasattr(model, "inference"):
                found = model.inference(chunk, asked, threshold=threshold)
            else:
                found = model.batch_predict_entities(chunk, asked, threshold=threshold)
            for text, entities in zip(chunk, found, strict=True):
                if merge:
                    entities = merge_adjacent(text, entities)
                yield _unique(e["text"] for e in entities)

    return spans


def merge_adjacent(text: str, entities: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """NuNER Zero tags a title word by word: its model card merges entities that touch or are
    one space apart into one, as done here."""
    merged: list[dict[str, Any]] = []
    for e in sorted(entities, key=lambda e: e["start"]):
        if merged and e["start"] - merged[-1]["end"] <= 1:
            merged[-1]["end"] = e["end"]
            merged[-1]["text"] = text[merged[-1]["start"] : e["end"]]
        else:
            merged.append({"start": e["start"], "end": e["end"], "text": e["text"]})
    return merged


def _spacy() -> Spanner:
    import spacy

    nlp = spacy.load(SPACY_MODEL)

    def spans(texts: Sequence[str]) -> Iterator[list[str]]:
        for doc in nlp.pipe(texts, batch_size=32):
            yield _unique(ent.text for ent in doc.ents if ent.label_ == SPACY_LABEL)

    return spans


def _flair(name: str, device: str, batch: int = 16) -> Spanner:
    import flair
    import torch
    from flair.data import Sentence
    from flair.models import SequenceTagger

    flair.device = torch.device(device)
    tagger = SequenceTagger.load(name)

    def spans(texts: Sequence[str]) -> Iterator[list[str]]:
        for i in range(0, len(texts), batch):
            sentences = [Sentence(t) for t in texts[i : i + batch]]
            tagger.predict(sentences, mini_batch_size=batch)
            for sentence in sentences:
                yield _unique(s.text for s in sentence.get_spans("ner") if s.tag == SPACY_LABEL)

    return spans


def _token(name: str, device: str, batch: int = 32) -> Spanner:
    """A fine-tuned token classifier over the words `finetune.words` splits a story into, its
    B-/I- tags read back into spans of the original text."""
    import torch
    from transformers import AutoModelForTokenClassification, AutoTokenizer

    from spike_ml.finetune import words

    tokenizer = AutoTokenizer.from_pretrained(name)
    model = AutoModelForTokenClassification.from_pretrained(name).to(device)
    model.eval()
    labels = model.config.id2label

    def spans(texts: Sequence[str]) -> Iterator[list[str]]:
        for i in range(0, len(texts), batch):
            chunk = list(texts[i : i + batch])
            split = [words(t) for t in chunk]
            enc = tokenizer(
                [[w for w, _, _ in ws] for ws in split],
                is_split_into_words=True,
                truncation=True,
                max_length=256,
                padding=True,
                return_tensors="pt",
            )
            with torch.no_grad():
                logits = model(**{k: v.to(device) for k, v in enc.items()}).logits
            predicted = logits.argmax(-1).cpu().tolist()
            for j, (text, ws) in enumerate(zip(chunk, split, strict=True)):
                tags = ["O"] * len(ws)
                seen: set[int] = set()
                for pos, w in enumerate(enc.word_ids(j)):
                    if w is not None and w not in seen:
                        seen.add(w)
                        tags[w] = labels[predicted[j][pos]]
                yield _unique(text[a:b] for a, b in bio_spans(ws, tags))

    return spans


def bio_spans(ws: Sequence[tuple[str, int, int]], tags: Sequence[str]) -> list[tuple[int, int]]:
    """Character spans from per-word B-/I-/O tags. An I- with no B- before it opens a span."""
    out: list[tuple[int, int]] = []
    open_: list[int] | None = None
    for (_, start, end), tag in zip(ws, tags, strict=True):
        if tag.startswith("B-") or (tag.startswith("I-") and open_ is None):
            if open_ is not None:
                out.append((open_[0], open_[1]))
            open_ = [start, end]
        elif tag.startswith("I-") and open_ is not None:
            open_[1] = end
        else:
            if open_ is not None:
                out.append((open_[0], open_[1]))
            open_ = None
    if open_ is not None:
        out.append((open_[0], open_[1]))
    return out


def every_run_of_words(text: str) -> list[str]:
    """The ceiling tagger (D-3039.14): every contiguous run of words, so any title the text
    holds is tagged."""
    from spike_ml.finetune import words

    ws = words(text)
    return [text[ws[a][1] : ws[b][2]] for a in range(len(ws)) for b in range(a, len(ws))]


def _unique(spans: Any) -> list[str]:
    seen: dict[str, str] = {}
    for s in spans:
        s = str(s).strip().strip("'\"‘’“”")
        if s and normalize(s) not in seen:
            seen[normalize(s)] = s
    return list(seen.values())


def tag_rows(
    rows: Sequence[Row], tagger: str, model: str | None = None, device: str = "cpu"
) -> tuple[list[Row], dict[str, Any]]:
    """Tag every row, and report what it cost (D-3039.2): the seconds to load the tagger,
    then the process's CPU seconds and the wall seconds of tagging alone, and the process's
    peak memory. `model` is a fine-tuned directory in place of the shipped checkpoint."""
    texts = [story_text(r) for r in rows]
    t0 = time.perf_counter()
    spanner = load_tagger(tagger, model, device)
    t1, c1 = time.perf_counter(), time.process_time()
    found = list(spanner(texts))
    t2, c2 = time.perf_counter(), time.process_time()
    tagged = [
        {"url": r["url"], **match_spans(spans, r["candidates"])}
        for r, spans in zip(rows, found, strict=True)
    ]
    n = len(rows)
    return tagged, {
        "tagger": tagger,
        "model": model or TAGGERS[tagger][1],
        "device": device,
        "stories": n,
        "load_seconds": round(t1 - t0, 1),
        "tag_wall_seconds": round(t2 - t1, 1),
        "tag_cpu_seconds": round(c2 - c1, 1),
        "cpu_seconds_per_1000": round((c2 - c1) / n * 1000, 1) if n else None,
        "peak_memory_mb": round(peak_memory_mb()),
        "threads": _threads(),
    }


def peak_memory_mb() -> float:
    """The process's peak resident memory: kilobytes on Linux, bytes on macOS."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _threads() -> int | None:
    try:
        import torch

        return torch.get_num_threads()
    except ImportError:
        return None


def ceiling_spans(rows: Sequence[Row]) -> dict[str, Row]:
    """The ceiling's spans by URL, every run of words in each story, for `title_recall`."""
    return {r["url"]: {"spans": every_run_of_words(story_text(r))} for r in rows}


def match_rows(rows: Sequence[Row], spans: Mapping[str, Sequence[str]]) -> list[Row]:
    """Spans another tagger wrote (Haiku's), matched to each story's candidates."""
    return [
        {"url": r["url"], **match_spans(spans[r["url"]], r["candidates"])}
        for r in rows
        if r["url"] in spans
    ]


def title_misses(
    rows: Sequence[Row], labels: Mapping[str, Row], tagged: Mapping[str, Row]
) -> list[str]:
    """The URLs of the recall population's stories no tagged span names the film of."""
    out = []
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
            continue
        titles = film_titles(film)
        spans = tagged.get(row["url"], {}).get("spans", [])
        if not any(span_matches(normalize(s), t) for s in spans for t in titles):
            out.append(row["url"])
    return out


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
