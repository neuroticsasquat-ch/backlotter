"""TMDB's credit and franchise graph as signals (NEU-3039, spec D-3039.1, D-3039.6, D-3039.7).

Reads `spike_export.py credits`: one row per film and credit state, with the `days` that state
holds for. A state is the film's credits as they stood at a day's cut, rewound through TMDB's
change history, so a casting story is never shown the actor TMDB added after it (D-3039.1). A
film is listed for a day only when that day's candidate index held it, so the rows for a day
are also that day's catalog.

**Ranker features** (D-3039.6), per candidate: a full-name match on a credited person by credit
kind; a fuzzy and a surname-only match; how many credited people are named, plain and weighted
by kind; a character, a production company, the collection (fuzzily) and a placeholder title's
subject named.

**The people source** (D-3039.7): a candidate source that never reads a film's title. It
offers a story the films of the day's catalog whose credited people the story names in full,
scored by who they are and how many films they are credited on.
"""

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Self

from spike_ml.contract import Row, normalize, read_jsonl, story_text

# Crew jobs by the credit kind the features read.
JOB_KIND = {
    "Director": "director",
    "Writer": "writer",
    "Screenplay": "writer",
    "Story": "writer",
    "Novel": "writer",
    "Characters": "writer",
    "Author": "writer",
    "Producer": "producer",
    "Executive Producer": "producer",
    "Co-Producer": "producer",
    "Original Music Composer": "composer",
    "Music": "composer",
}
# The cast the link model is shown (`_CAST_LIMIT` in the index): the rest is "beyond".
SHOWN_CAST = 3
KINDS = ("cast_top", "cast_beyond", "director", "writer", "producer", "composer")
# How much a named person says about the film, by kind: the weighted count's weights.
KIND_WEIGHT = {
    "director": 3.0,
    "cast_top": 2.0,
    "writer": 2.0,
    "cast_beyond": 1.0,
    "producer": 1.0,
    "composer": 1.0,
}
SURNAME_MIN = 5
FUZZY_RATIO = 0.8
_GENERIC_CHARACTERS = {"himself", "herself", "self", "narrator", "voice", "themselves", "host"}
_COMPANY_SUFFIX = {
    "pictures",
    "picture",
    "films",
    "film",
    "studios",
    "studio",
    "entertainment",
    "productions",
    "production",
    "company",
    "inc",
    "llc",
    "ltd",
    "media",
    "group",
    "animation",
}
_PLACEHOLDER_TAIL = {"film", "movie", "project", "feature", "sequel", "untitled", "animated"}


@dataclass(frozen=True)
class Person:
    """A credited person as the features read them: the normalized name and its kind."""

    name: str
    kind: str

    @property
    def tokens(self) -> tuple[str, ...]:
        return tuple(self.name.split())

    @property
    def surname(self) -> str:
        return self.tokens[-1] if self.tokens else ""


@dataclass(frozen=True)
class FilmState:
    """One film's credits at one cut, normalized for matching."""

    film_id: str
    row: Row
    people: tuple[Person, ...]
    characters: tuple[str, ...]
    companies: tuple[str, ...]

    @property
    def shown_cast(self) -> list[str]:
        """The top-billed cast the link model is shown, rewound."""
        return [c["name"] for c in self.row["cast"][:SHOWN_CAST]]

    @property
    def director(self) -> str | None:
        names = [c["name"] for c in self.row["crew"] if c["job"] == "Director"]
        return ", ".join(names) if names else None


def film_state(row: Row) -> FilmState:
    people: dict[tuple[str, str], Person] = {}
    for i, c in enumerate(row["cast"]):
        kind = "cast_top" if i < SHOWN_CAST else "cast_beyond"
        _add(people, c["name"], kind)
    for c in row["crew"]:
        kind = JOB_KIND.get(c["job"])
        if kind:
            _add(people, c["name"], kind)
    characters = sorted(
        {part for c in row["cast"] for part in _character_names(c.get("character"))}
    )
    companies = sorted({v for c in row["companies"] for v in company_variants(c)})
    return FilmState(
        film_id=row["film_id"],
        row=row,
        people=tuple(people.values()),
        characters=tuple(characters),
        companies=tuple(companies),
    )


def _add(people: dict[tuple[str, str], Person], raw: str, kind: str) -> None:
    name = normalize(raw)
    if len(name.split()) >= 2 and (name, kind) not in people:
        people[name, kind] = Person(name, kind)


def _character_names(raw: str | None) -> list[str]:
    """A character credit's names: "Bruce Wayne / Batman" is two. A generic role ("Himself",
    "Narrator (voice)") or a short single word is none: it would match ordinary text."""
    if not raw:
        return []
    out = []
    for part in re.split(r"/|\(|\)|;", raw):
        name = normalize(part)
        if not name or name in _GENERIC_CHARACTERS or "uncredited" in name:
            continue
        if len(name.split()) >= 2 or len(name) >= 6:
            out.append(name)
    return out


def company_variants(raw: str) -> list[str]:
    """A company's name, and the name without a trailing generic word ("Warner Bros.
    Pictures" is named as "Warner Bros."). A variant under four letters is none."""
    name = normalize(raw)
    tokens = name.split()
    while len(tokens) > 1 and tokens[-1] in _COMPANY_SUFFIX:
        tokens = tokens[:-1]
    return sorted({v for v in (name, " ".join(tokens)) if len(v) >= 4})


class CreditBook:
    """The side file, by film and day."""

    def __init__(self, rows: Iterable[Row]):
        self._by: dict[tuple[str, str], FilmState] = {}
        self._days: dict[str, list[FilmState]] = defaultdict(list)
        for row in rows:
            state = film_state(row)
            for day in row["days"]:
                self._by[row["film_id"], day] = state
                self._days[day].append(state)

    @classmethod
    def load(cls, path: Path) -> Self:
        return cls(read_jsonl(path))

    def state(self, film_id: str, day: str) -> FilmState | None:
        return self._by.get((film_id, day))

    def catalog(self, day: str) -> list[FilmState]:
        return self._days.get(day, [])


# --- Matching ------------------------------------------------------------------------------


def contains(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def fuzzy_named(tokens: Sequence[str], name: Sequence[str]) -> bool:
    """Every token of a name matched, in order, by consecutive text tokens each at least
    `FUZZY_RATIO` alike and starting with the same letter ("Jon Hamm" for "John Hamm")."""
    k = len(name)
    for i in range(len(tokens) - k + 1):
        if tokens[i][:1] != name[0][:1]:
            continue
        if all(
            tokens[i + j][:1] == name[j][:1]
            and SequenceMatcher(None, tokens[i + j], name[j]).ratio() >= FUZZY_RATIO
            for j in range(k)
        ):
            return True
    return False


def unique_surnames(states: Iterable[FilmState]) -> set[str]:
    """Surnames of at least `SURNAME_MIN` letters that belong to exactly one credited person
    among the given films: only those may be counted alone (D-3039.6)."""
    owners: dict[str, set[str]] = defaultdict(set)
    for state in states:
        for p in state.people:
            if len(p.surname) >= SURNAME_MIN:
                owners[p.surname].add(p.name)
    return {s for s, names in owners.items() if len(names) == 1}


def placeholder_subject(titles: Sequence[str]) -> str:
    """A placeholder title's subject: "untitled james bond film" names "james bond"."""
    for t in titles:
        tokens = t.split()
        if tokens[:1] == ["untitled"]:
            tokens = tokens[1:]
            while tokens and tokens[-1] in _PLACEHOLDER_TAIL:
                tokens = tokens[:-1]
            subject = " ".join(tokens)
            if len(subject) >= 4:
                return subject
    return ""


def collection_named(text_tokens: set[str], collection: str | None) -> bool:
    """Every word of three letters or more of the collection's name, "collection" aside,
    found in the text in any order: "The Conjuring Collection" in "a new Conjuring film"."""
    if not collection:
        return False
    words = [w for w in normalize(collection).split() if len(w) >= 3 and w != "collection"]
    return bool(words) and all(w in text_tokens for w in words)


PEOPLE_FEATURES = (
    *(f"named_{k}" for k in KINDS),
    "fuzzy_person",
    "surname_only",
    "people_named",
    "people_weighted",
    "character_named",
    "company_named",
    "collection_fuzzy",
    "placeholder_subject",
)


def credit_features(
    text: str,
    tokens: Sequence[str],
    state: FilmState | None,
    surnames: set[str],
    titles: Sequence[str],
) -> list[float]:
    """The new features for one candidate (D-3039.6), from its rewound credits. A candidate
    with no credit state (no row for the day) reads all zeros but the placeholder's subject."""
    subject = placeholder_subject(titles)
    tail = [float(contains(text, subject))]
    if state is None:
        return [0.0] * (len(PEOPLE_FEATURES) - 1) + tail
    token_set = set(tokens)
    by_kind = dict.fromkeys(KINDS, 0.0)
    named: set[str] = set()
    weighted = 0.0
    fuzzy = surname = 0.0
    for p in state.people:
        if contains(text, p.name):
            by_kind[p.kind] = 1.0
            if p.name not in named:
                named.add(p.name)
            weighted += KIND_WEIGHT[p.kind]
        elif fuzzy_named(tokens, p.tokens):
            fuzzy = 1.0
            named.add(p.name)
            weighted += KIND_WEIGHT[p.kind] / 2
        elif p.surname in surnames and p.surname in token_set:
            surname = 1.0
            named.add(p.name)
            weighted += KIND_WEIGHT[p.kind] / 2
    return [
        *by_kind.values(),
        fuzzy,
        surname,
        float(len(named)),
        weighted,
        float(any(contains(text, c) for c in state.characters)),
        float(any(contains(text, c) for c in state.companies)),
        float(collection_named(token_set, state.row.get("collection"))),
        *tail,
    ]


def story_tokens(row: Mapping[str, Any]) -> tuple[str, list[str]]:
    text = normalize(story_text(row))
    return text, text.split()


# --- The people source (D-3039.7) ------------------------------------------------------


@dataclass
class PeopleIndex:
    """One day's catalog by credited person: full name → films, with each person's kinds."""

    films: dict[str, dict[str, str]] = field(default_factory=dict)
    states: dict[str, FilmState] = field(default_factory=dict)
    longest: int = 1

    @classmethod
    def of(cls, states: Iterable[FilmState]) -> Self:
        index = cls()
        for state in states:
            index.states[state.film_id] = state
            for p in state.people:
                kinds = index.films.setdefault(p.name, {})
                # The strongest kind a person holds on a film is the one that counts.
                if KIND_WEIGHT[p.kind] > KIND_WEIGHT.get(kinds.get(state.film_id, ""), 0):
                    kinds[state.film_id] = p.kind
                index.longest = max(index.longest, len(p.tokens))
        return index


def named_people(tokens: Sequence[str], index: PeopleIndex) -> set[str]:
    """Every credited person the story names in full, by n-gram lookup."""
    found = set()
    for n in range(2, index.longest + 1):
        for i in range(len(tokens) - n + 1):
            name = " ".join(tokens[i : i + n])
            if name in index.films:
                found.add(name)
    return found


def people_scores(tokens: Sequence[str], index: PeopleIndex) -> dict[str, float]:
    """Each film's score: over the people the story names, their kind's weight divided by the
    log of how many films of the day's catalog credit them, so a prolific producer says less
    than a director with one film in the works."""
    scores: dict[str, float] = defaultdict(float)
    for name in named_people(tokens, index):
        films = index.films[name]
        spread = math.log(1 + len(films))
        for film_id, kind in films.items():
            scores[film_id] += KIND_WEIGHT[kind] / spread
    return scores


def people_source(
    rows: Sequence[Row], book: CreditBook, *, min_score: float, top: int
) -> list[Row]:
    """The films the people source offers each story: at most `top`, scored at least
    `min_score`, best first. `added` are those retrieval did not offer."""
    by_day: dict[str, PeopleIndex] = {}
    out = []
    for row in rows:
        day = row["day"]
        if day not in by_day:
            by_day[day] = PeopleIndex.of(book.catalog(day))
        _, tokens = story_tokens(row)
        scores = people_scores(tokens, by_day[day])
        ranked = sorted(
            ((s, f) for f, s in scores.items() if s >= min_score), key=lambda t: (-t[0], t[1])
        )[:top]
        retrieved = {c["film_id"] for c in row["candidates"]}
        states = by_day[day].states
        out.append(
            {
                "url": row["url"],
                "film_ids": [f for _, f in ranked],
                "tmdb_ids": [states[f].row.get("tmdb_id") for _, f in ranked],
                "scores": [round(s, 4) for s, _ in ranked],
                "added": [f for _, f in ranked if f not in retrieved],
            }
        )
    return out


def candidate_row(state: FilmState, n: int) -> Row:
    """A people-source film in the export's candidate shape, for the labeller and the ranker."""
    r = state.row
    return {
        "n": n,
        "film_id": r["film_id"],
        "tmdb_id": r.get("tmdb_id"),
        "title": r["title"],
        "original_title": r.get("original_title"),
        "titles": r.get("titles") or [],
        "year": r.get("year"),
        "director": state.director,
        "cast": state.shown_cast,
        "collection": r.get("collection"),
        "genres": [],
        "overview": r.get("overview") or "",
        "score": 0.0,
        "source": "people",
    }
