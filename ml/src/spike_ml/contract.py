"""The file contract with the harness (NEU-3037, spec D-3031.15).

`ml/` never imports `upmovies`, and no script under `scripts/` imports an ML library: they
exchange JSONL files under `spike-data/`. This module reads the harness's files and owns the
one title matcher every tagger is scored with, so the comparison cannot favour one of them.

**Read** (written by `scripts/spike_export.py` and `scripts/spike_label.py`):

- rows: one story per line, with `url`, `title`, `dek`, `day` and `candidates`, each candidate
  with `film_id`, `title`, `original_title` and `titles` among others. Fixture rows carry
  `labels` (the hand labels, `should_publish` among them).
- labels: one model label per line, with `url`, `film_id` and `should_publish`.

**Written** (read by `scripts/replay_arrangement.py` and `scripts/spike_score.py`):

- spans: `{"url", "spans", "matched_film_ids", "unmatched_spans"}`. `matched_film_ids` are the
  story's candidates a span names; `unmatched_spans` name none of them.
- scores: `{"url", "score"}`, a news-value score in `[0, 1]`.
- ranks: `{"url", "film_ids", "scores"}`, the story's candidates re-ordered best first.
- vectors: `{"url", "vector"}`, a story's headline and dek embedded by a sentence encoder,
  unit length (`spike_ml.embed`, NEU-3045). `scripts/spike_dupes.py` reads them.
"""

import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

Row = dict[str, Any]


def read_jsonl(path: str | Path) -> list[Row]:
    with Path(path).open() as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> int:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with out.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


def story_text(row: Mapping[str, Any]) -> str:
    """What every pre-model step reads: the headline and the dek, as the link prompt shows
    them."""
    dek = row.get("dek") or ""
    return f"{row['title']}. {dek}" if dek else row["title"]


# --- Title matching ----------------------------------------------------------------------

_PUNCT = re.compile(r"[^\w\s]")
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Casefolded, accents and punctuation dropped, `&` read as `and`, a leading article
    dropped. "The Batman: Part II" and "batman part ii" are the same title."""
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = folded.casefold().replace("&", " and ")
    folded = _SPACE.sub(" ", _PUNCT.sub(" ", folded)).strip()
    for article in ("the ", "a ", "an "):
        if folded.startswith(article) and len(folded) > len(article):
            return folded[len(article) :]
    return folded


def film_titles(candidate: Mapping[str, Any]) -> list[str]:
    titles = [candidate["title"], candidate.get("original_title") or ""]
    titles += list(candidate.get("titles") or [])
    return sorted({t for t in (normalize(t) for t in titles) if t})


def span_matches(span: str, title: str) -> bool:
    """Whether a tagged span names a film title, both already normalized.

    Equal; or the title inside the span on word boundaries (a span "shrek 5 trailer" names
    "shrek 5"), when the title is not a single short word; or the span inside the title,
    covering at least 60% of its words, when the span has two words or more ("avengers
    doomsday" names "avengers doomsday part", "avengers" does not)."""
    if not span or not title:
        return False
    if span == title:
        return True
    t_words, s_words = title.split(), span.split()
    if (len(t_words) >= 2 or len(title) >= 6) and f" {title} " in f" {span} ":
        return True
    return len(s_words) >= 2 and f" {span} " in f" {title} " and len(s_words) / len(t_words) >= 0.6


def match_spans(spans: Sequence[str], candidates: Sequence[Mapping[str, Any]]) -> Row:
    """Which of a story's candidates its spans name, and which spans name none of them."""
    normalized = [(s, normalize(s)) for s in spans]
    matched: list[str] = []
    named = set()
    for c in candidates:
        titles = film_titles(c)
        hits = [raw for raw, ns in normalized if any(span_matches(ns, t) for t in titles)]
        if hits:
            matched.append(c["film_id"])
            named.update(hits)
    return {
        "spans": list(spans),
        "matched_film_ids": matched,
        "unmatched_spans": [raw for raw, _ in normalized if raw not in named],
    }


def labelled_film(row: Mapping[str, Any], labels: Mapping[str, Row]) -> str | None:
    """The film a story is labelled `about`, should-publish or not: the fixture's hand label
    (by TMDB id, resolved to the candidate carrying it), else the model label's."""
    if "labels" in row:
        hand = row["labels"]
        if hand.get("relation") != "about":
            return None
        return next(
            (c["film_id"] for c in row["candidates"] if c.get("tmdb_id") == hand["film_tmdb_id"]),
            None,
        )
    label = labels.get(row["url"])
    return label.get("film_id") if label else None


def should_publish(row: Mapping[str, Any], labels: Mapping[str, Row]) -> bool:
    if "labels" in row:
        return bool(row["labels"]["should_publish"])
    label = labels.get(row["url"])
    return bool(label and label["should_publish"])
