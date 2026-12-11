"""The link rule: a rule verdict for one story from its candidate set. Pure — no I/O.

A **rule verdict** is a link verdict reached with no model call (`CONTEXT.md`). `decide` is
the one implementation of it: the offline measurement harness imports it, and the pipeline,
if the measurement lets it, calls the same function, so the path that is measured is the
path that ships (project spec `bl-rule-verdicts-project-spec.md` §4.2).

**It reads only what the model reads**: the headline, the dek the classifier is shown
(callers pass `linker.story_dek(story)`, which is not imported here because `linker` carries
the model client's types), and the candidates actually offered — the set under the cap, not
everything that cleared the threshold.

Two matchers, both on `significant_tokens`, so case, punctuation and stopwords are
normalized the way retrieval normalizes them:

* **Title phrase match** — one of a candidate's titles (primary, original or alternative)
  appears as a contiguous run of its significant tokens.
* **Person match** — the candidate's director, or one of the billed cast `IndexedFilm`
  carries, appears as a contiguous run of the full name's tokens.

What "contiguous" means follows from the normalization, and M1 tuning reads it this way:

* **Contiguity is over significant tokens**, not raw words. Stopwords and single characters
  are dropped before the run is checked, so "Fire and Ash" matches "fire & ash", and a
  sequel number is invisible: "Heat 2" tokenizes to `heat` and so matches any story naming
  *Heat*. Initials go the same way ("Michael B. Jordan" runs as `michael jordan`).
* **Headline and dek are matched separately**, so a run cannot be stitched together from the
  headline's last word and the dek's first. Retrieval joins the two; the rule is stricter,
  which on the reject side means a title split across the boundary does not block a
  rejection. A boundary-spanning title is a phrase no reader would see as one.
* **Co-directors are matched one by one.** The index carries a film's directors joined as
  "A, B", so the field is split back into names; a story naming either one matches.
* A title or name that tokenizes to nothing never matches.

The starting rule, which M1 tunes:

1. **Rule link** (`title+person`) when exactly one candidate has a title phrase match and
   that candidate also has a person match.
2. **Rule rejection** (`no-title-no-person`) when no candidate has a match of either kind
   and none carries a placeholder title.
3. **Undecided** otherwise: the rule declines and the model decides.

An empty candidate set is the zero-candidate rejection (`no-candidates`, ADR-0009), the
first rule rejection, named as such rather than folded into the general one.

Evidence is JSON-shaped (film ids as strings), because the stored form of a rule verdict
is a JSONB column."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from upmovies.link.retrieval.index import IndexedFilm
from upmovies.link.retrieval.normalize import significant_tokens
from upmovies.link.retrieval.select import CandidateSet

RuleOutcome = Literal["link", "reject", "undecided"]

RULE_TITLE_PERSON = "title+person"
RULE_NO_TITLE_NO_PERSON = "no-title-no-person"
RULE_NO_CANDIDATES = "no-candidates"
# No rule fired: the story is undecided.
RULE_NONE = "none"

# How `build_candidate_index` joins a film's directors into `IndexedFilm.director`.
_DIRECTOR_SEPARATOR = ", "


@dataclass(frozen=True)
class RuleVerdict:
    """The rule's answer for one story, with the rule that fired and its evidence."""

    outcome: RuleOutcome
    film_id: UUID | None  # set only when outcome == "link"
    rule: str
    evidence: dict[str, Any] = field(default_factory=dict)


def _contains_run(text_tokens: Sequence[str], run: Sequence[str]) -> bool:
    """True when `run` appears in `text_tokens` as a contiguous, in-order run.

    An empty run never matches: a title or name with no significant token says nothing."""
    width = len(run)
    if width == 0:
        return False
    return any(
        tuple(text_tokens[start : start + width]) == tuple(run)
        for start in range(len(text_tokens) - width + 1)
    )


def _first_match(
    texts: Sequence[Sequence[str]], phrases: Iterable[tuple[str, Sequence[str]]]
) -> str | None:
    """The first phrase (as written) whose tokens run contiguously in one of `texts`."""
    for phrase, tokens in phrases:
        if any(_contains_run(text, tokens) for text in texts):
            return phrase
    return None


def _title_match(film: IndexedFilm, texts: Sequence[Sequence[str]]) -> str | None:
    return _first_match(texts, ((t.text, t.tokens) for t in film.titles))


def _person_match(film: IndexedFilm, texts: Sequence[Sequence[str]]) -> str | None:
    directors = film.director.split(_DIRECTOR_SEPARATOR) if film.director else []
    people = (*directors, *film.cast)
    return _first_match(texts, ((name, significant_tokens(name)) for name in people))


def decide(headline: str, dek: str, candidates: CandidateSet) -> RuleVerdict:
    """The rule verdict for a story: a rule link, a rule rejection, or undecided."""
    offered = [c.film for c in candidates.candidates]
    if not offered:
        return RuleVerdict(outcome="reject", film_id=None, rule=RULE_NO_CANDIDATES)

    texts = (significant_tokens(headline), significant_tokens(dek))
    titles = [(film, title) for film in offered if (title := _title_match(film, texts))]
    people = [(film, person) for film in offered if (person := _person_match(film, texts))]
    placeholder = any(film.is_placeholder for film in offered)

    if len(titles) == 1:
        film, title = titles[0]
        person = next((p for f, p in people if f.film_id == film.film_id), None)
        if person is not None:
            return RuleVerdict(
                outcome="link",
                film_id=film.film_id,
                rule=RULE_TITLE_PERSON,
                evidence={"title": title, "person": person},
            )

    if not titles and not people and not placeholder:
        # The evidence for a rejection is what was searched and found wanting.
        return RuleVerdict(
            outcome="reject",
            film_id=None,
            rule=RULE_NO_TITLE_NO_PERSON,
            evidence={"candidates": len(offered)},
        )

    return RuleVerdict(
        outcome="undecided",
        film_id=None,
        rule=RULE_NONE,
        evidence={
            "title_matches": [{"film_id": str(f.film_id), "title": t} for f, t in titles],
            "person_matches": [{"film_id": str(f.film_id), "person": p} for f, p in people],
            "placeholder": placeholder,
        },
    )
