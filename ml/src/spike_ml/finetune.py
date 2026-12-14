"""Fine-tuning the taggers (NEU-3037, spec D-3031.8; NEU-3039, spec D-3039.3 to D-3039.16).

Every trainable tagger is fine-tuned once from its shipped checkpoint, on production's linked
stories fetched before the training weeks (`spike_export.py history`): the linked film's TMDB
titles found in the story's text are its spans. The fixture and the training weeks are then
both unseen (D-3039.4). Two further rounds add data from before the training weeks only:

- **Title swapping** (D-3039.14): each history example copied four times, its title span
  replaced each time by the title of a catalog film drawn at random with a fixed seed, never
  one the fixture's or the training weeks' labels name.
- **The archive** (D-3039.16): every story fetched before the training weeks, its spans
  Haiku 5.5's titles found in its text plus, where production linked it, the film's titles;
  every story with a span, and as many with none, drawn with a fixed seed.

The GLiNER family trains through GLiNER's own `train_model` with NEU-3037's recipe; the
DeBERTa token classifier through the Hugging Face Trainer with the token-classification
defaults. NEU-3037's training-week examples (`examples`) are kept for its fine-tune's record.

GLiNER reads words, split as its own splitter does, and a span is a pair of word positions,
both inclusive.
"""

import random
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from spike_ml.contract import Row, labelled_film, story_text

WORD = re.compile(r"\w+(?:[-_]\w+)*|\S")
LABEL = "film title"


def words(text: str) -> list[tuple[str, int, int]]:
    return [(m.group(), m.start(), m.end()) for m in WORD.finditer(text)]


def find_spans(text: str, needles: Iterable[str]) -> list[tuple[int, int]]:
    """Each needle's occurrences in `text`, case ignored, as word positions. An occurrence
    that starts or ends inside a word is not one: "Up" is not in "Upgrade"."""
    tokens = words(text)
    starts = {s: i for i, (_, s, _) in enumerate(tokens)}
    ends = {e: i for i, (_, _, e) in enumerate(tokens)}
    found: set[tuple[int, int]] = set()
    lowered = text.casefold()
    for needle in needles:
        needle = needle.strip()
        if not needle:
            continue
        at = lowered.find(needle.casefold())
        while at != -1:
            stop = at + len(needle)
            if at in starts and stop in ends:
                found.add((starts[at], ends[stop]))
            at = lowered.find(needle.casefold(), at + 1)
    return _outermost(found)


def _outermost(spans: set[tuple[int, int]]) -> list[tuple[int, int]]:
    """Spans not inside another: "Dune" inside "Dune: Part Three" is the same mention."""
    return sorted(
        s for s in spans if not any(o != s and o[0] <= s[0] and s[1] <= o[1] for o in spans)
    )


def _example(text: str, needles: Iterable[str]) -> dict[str, Any] | None:
    spans = find_spans(text, needles)
    if not spans:
        return None
    return {
        "tokenized_text": [w for w, _, _ in words(text)],
        "ner": [[a, b, LABEL] for a, b in spans],
    }


def history_examples(rows: Sequence[Row]) -> list[dict[str, Any]]:
    """Production's linked stories before the training weeks, the linked film's TMDB titles
    as their spans. A story naming none of them in its text is left out."""
    out = (_example(story_text(r), r["titles"]) for r in rows)
    return [e for e in out if e is not None]


def examples(
    rows: Sequence[Row], labels: Mapping[str, Row], haiku: Mapping[str, Sequence[str]]
) -> list[dict[str, Any]]:
    """GLiNER training examples from the training weeks' should-publish stories, the ones
    Haiku 5.5 extracted titles for. A story with no span found in its text is left out: it
    would teach the tagger that its title is not one."""
    out = []
    for row in rows:
        label = labels.get(row["url"])
        if not (label and label["should_publish"]) or row["url"] not in haiku:
            continue
        film_id = labelled_film(row, labels)
        film = next((c for c in row["candidates"] if c["film_id"] == film_id), None)
        if film is None:
            continue
        titles = [film["title"], film.get("original_title") or "", *(film.get("titles") or [])]
        example = _example(story_text(row), [*titles, *haiku[row["url"]]])
        if example is not None:
            out.append(example)
    return out


Example = dict[str, Any]


def swapped(
    data: Sequence[Example], titles: Sequence[str], *, copies: int = 4, seed: int = 0
) -> list[Example]:
    """Each example copied `copies` times, every title span in a copy replaced by the words of
    one title drawn from `titles`. The context stays a real headline (D-3039.14)."""
    rng = random.Random(seed)
    out = []
    for ex in data:
        for _ in range(copies):
            new = [w for w, _, _ in words(rng.choice(titles))]
            tokens: list[str] = []
            ner: list[list[Any]] = []
            at = 0
            for a, b, label in sorted(ex["ner"]):
                tokens += ex["tokenized_text"][at:a]
                ner.append([len(tokens), len(tokens) + len(new) - 1, label])
                tokens += new
                at = b + 1
            tokens += ex["tokenized_text"][at:]
            out.append({"tokenized_text": tokens, "ner": ner})
    return out


def swap_titles(catalog: Sequence[Row], excluded_tmdb_ids: Iterable[int | None]) -> list[str]:
    """The catalog's titles a swap may draw: one per film, never a film the fixture's or the
    training weeks' labels name, and no placeholder ("Untitled …")."""
    excluded = {t for t in excluded_tmdb_ids if t is not None}
    titles = {}
    for film in catalog:
        title = film["title"]
        if film.get("tmdb_id") in excluded or title.lower().startswith("untitled"):
            continue
        titles[film["film_id"]] = title
    return sorted(set(titles.values()))


def archive_examples(
    rows: Sequence[Row], haiku: Mapping[str, Sequence[str]], *, seed: int = 0
) -> tuple[list[Example], dict[str, int]]:
    """The archive's examples (D-3039.16): every story with a span found in its text, and as
    many drawn at random from those Haiku found no title in. A story Haiku named a title in
    that is not in its text is neither: it would teach that a title is not one."""
    positives, negatives = [], []
    unfound = 0
    for row in rows:
        if row["url"] not in haiku:
            continue
        found = list(haiku[row["url"]])
        example = _example(story_text(row), [*found, *(row.get("titles") or [])])
        if example is not None:
            positives.append(example)
        elif found:
            unfound += 1
        else:
            negatives.append(
                {"tokenized_text": [w for w, _, _ in words(story_text(row))], "ner": []}
            )
    drawn = random.Random(seed).sample(negatives, min(len(positives), len(negatives)))
    data = positives + drawn
    random.Random(seed).shuffle(data)
    counts = {
        "labelled": sum(1 for r in rows if r["url"] in haiku),
        "with_span": len(positives),
        "without_span_drawn": len(drawn),
        "without_span_available": len(negatives),
        "haiku_title_not_in_text": unfound,
    }
    return data, counts


def train_gliner(
    base: str, data: Sequence[Example], out: Path, *, epochs: int, device: str, batch: int = 8
) -> dict[str, Any]:
    """NEU-3037's recipe: learning rate 5e-6, 1e-5 for the span head, focal loss. Only the final
    model is written, to `out`: no checkpoint is saved, and the trainer's working directory is
    a temporary one, removed when training ends."""
    from gliner import GLiNER

    model = GLiNER.from_pretrained(base)
    steps = epochs * -(-len(data) // batch)
    started = time.perf_counter()
    with TemporaryDirectory() as scratch:
        model.train_model(
            train_dataset=list(data),
            eval_dataset=None,
            output_dir=scratch,
            learning_rate=5e-6,
            others_lr=1e-5,
            weight_decay=0.01,
            per_device_train_batch_size=batch,
            max_steps=steps,
            save_strategy="no",
            focal_loss_alpha=0.75,
            focal_loss_gamma=2,
            use_cpu=device == "cpu",
            dataloader_num_workers=0,
            report_to=[],
        )
    model.save_pretrained(str(out))
    return {"steps": steps, "train_seconds": round(time.perf_counter() - started)}


TOKEN_LABELS = ("O", "B-TITLE", "I-TITLE")


def word_tags(example: Example) -> list[int]:
    """Per-word label ids from an example's word-position spans."""
    tags = [0] * len(example["tokenized_text"])
    for a, b, _ in example["ner"]:
        tags[a] = 1
        for i in range(a + 1, b + 1):
            tags[i] = 2
    return tags


def train_token(
    base: str, data: Sequence[Example], out: Path, *, epochs: int, device: str, batch: int = 8
) -> dict[str, Any]:
    """A token classifier over the same word splits, B-/I-TITLE tags on each word's first
    sub-token, with the Trainer's token-classification defaults (learning rate 2e-5). Like
    `train_gliner`, it writes only the final model."""
    from transformers import (
        AutoModelForTokenClassification,
        AutoTokenizer,
        DataCollatorForTokenClassification,
        Trainer,
        TrainingArguments,
    )

    tokenizer = AutoTokenizer.from_pretrained(base)
    model = AutoModelForTokenClassification.from_pretrained(
        base,
        num_labels=len(TOKEN_LABELS),
        id2label=dict(enumerate(TOKEN_LABELS)),
        label2id={label: i for i, label in enumerate(TOKEN_LABELS)},
    )

    def encode(ex: Example) -> dict[str, Any]:
        enc = tokenizer(
            ex["tokenized_text"], is_split_into_words=True, truncation=True, max_length=256
        )
        tags, seen, labels = word_tags(ex), set(), []
        for w in enc.word_ids():
            if w is None or w in seen:
                labels.append(-100)
            else:
                seen.add(w)
                labels.append(tags[w])
        return {**enc, "labels": labels}

    encoded = [encode(ex) for ex in data]
    started = time.perf_counter()
    with TemporaryDirectory() as scratch:
        args = TrainingArguments(
            output_dir=scratch,
            num_train_epochs=epochs,
            learning_rate=2e-5,
            per_device_train_batch_size=batch,
            save_strategy="no",
            report_to=[],
            use_cpu=device == "cpu",
            dataloader_num_workers=0,
            remove_unused_columns=False,
        )
        trainer = Trainer(
            model=model,
            args=args,
            train_dataset=encoded,
            data_collator=DataCollatorForTokenClassification(tokenizer),
        )
        result = trainer.train()
    trainer.save_model(str(out))
    tokenizer.save_pretrained(str(out))
    return {"steps": result.global_step, "train_seconds": round(time.perf_counter() - started)}
