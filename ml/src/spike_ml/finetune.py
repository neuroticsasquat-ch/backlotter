"""Fine-tuning the tagger, when it trails the ceiling (NEU-3037, spec D-3031.8).

Triggered when the best shipped tagger's title recall trails Haiku 5.5's by more than 0.05.
One tagger is fine-tuned, GLiNER; the fixture is what it is measured on, so no fixture story
is trained on. Its span labels are derived (spec § *Training data*): the labelled film's title
found in the story's text, plus Haiku 5.5's extraction for the titles of other films, on the
training weeks; and the film production linked, its TMDB titles found in the text, on the
stories before them (`spike_export.py history`). Production's link is a noisier label than
the training weeks' and has no spans for other films, but there are five times as many.

GLiNER reads words, split as its own splitter does, and a span is a pair of word positions,
both inclusive.
"""

import re
from collections.abc import Iterable, Mapping, Sequence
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
