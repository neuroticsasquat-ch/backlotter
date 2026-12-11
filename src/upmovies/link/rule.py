"""The link rule: a rule verdict for one story from its candidate set. Pure — no I/O.

A **rule verdict** is a link verdict reached with no model call (`CONTEXT.md`). `decide` is
the one implementation of it: the offline measurement harness imports it, and the pipeline,
if the measurement lets it, calls the same function, so the path that is measured is the
path that ships (project spec `bl-rule-verdicts-project-spec.md` §4.2).

**It reads only what the model reads**: the headline, the dek the classifier is shown
(callers pass `linker.story_dek(story)`, which is not imported here because `linker` carries
the model client's types), and the candidates actually offered — the set under the cap, not
everything that cleared the threshold. It calls no model.

This is the rule as M1 tuning froze it (NEU-2949), on the tuning weeks only. The figures for
the starting rule and this one, and the commit that froze it, are in the measurement note
`docs/measurements/2026-12-10-neu-2949-rule-verdicts.md`. A change after the hold-out has
been read voids the hold-out (spec §4.3).

**The rules**, each with a stable name, checked in this order:

1. `no-candidates` — **rule rejection**. Retrieval offered nothing (ADR-0009).
2. `quoted-title+person` — **rule link**. Exactly one candidate has a title the story
   quotes, that candidate also has a person match, and the headline trips no news-value
   veto.
3. `no-credible-mention` — **rule rejection**. No candidate has any *credible mention*
   (below).
4. Otherwise **undecided** (`none`): the rule declines and the model decides.

**News-value vetoes** stop a rule link, leaving the story undecided: `speech`, a headline
built on what someone said ("X Says …", "Y Teases …"), and `coverage`, a piece about
coverage of a film rather than its making (a review, red-carpet photos, box office, a
lineup). Identity is not the whole verdict: about 30% of the stories the model found a
tracked film in were declined on news value (spec §3.3).

**A credible mention** of a candidate is any one of:

* **title** — one of its titles (primary, original or alternative) of two or more
  significant tokens, as a contiguous run.
* **quoted title** — one of its titles, of any length, as a quoted span: ‘Weapons’,
  “Weapons”. Trade headlines quote film titles; a quoted span is not a common word.
* **title word** — a one-token title that is *cued* or *stands alone capitalized*. A bare
  one-token title is not credible: in a title-case headline "After", "October" and "The
  One" match on every other story. It is credible when
  * a film noun follows it ("Narnia Movie", "Steps Trailer", "Tangled Live-Action
    Remake") or a capitalized possessive precedes it ("Marvel's X-Men"), as the title is
    written; or
  * the sentence-case dek has it capitalized with no capitalized neighbour ("for Gundam
    fans"), so it is a name of its own rather than part of one ("Stephen King",
    "Black Rabbit"). A month or weekday never counts.
* **placeholder** — the name inside a placeholder title: "Untitled James Bond Film" is
  mentioned by "James Bond". The words naming the kind of film ("film", "sequel",
  "thriller") are dropped first; a one-word name needs a quote or a cue, as a title word
  does.
* **franchise** — the part of a title before its colon, of two or more tokens: "Star
  Wars" for *Star Wars: Starfighter*.
* **person** — the candidate's director, or one of the billed cast `IndexedFilm` carries,
  as a contiguous run of the full name's tokens.

Runs are over `significant_tokens`, so case, punctuation and stopwords are normalized the
way retrieval normalizes them:

* **Contiguity is over significant tokens**, not raw words. Stopwords and single characters
  are dropped before the run is checked, so "Fire and Ash" matches "fire & ash", and a
  sequel number is invisible: "Heat 2" tokenizes to `heat`. Initials go the same way
  ("Michael B. Jordan" runs as `michael jordan`).
* **Headline and dek are matched separately**, so a run cannot be stitched together from the
  headline's last word and the dek's first.
* **Co-directors are matched one by one.** The index carries a film's directors joined as
  "A, B", so the field is split back into names.
* A title or name that tokenizes to nothing never matches.

Token runs read the text as the model is shown it, markup and all, with only its entities
decoded: a dek's link can carry the title in its URL. The signals that read case, quotes and
neighbouring words read it with its tags removed, so an attribute is not a word.

Evidence is JSON-shaped (film ids as strings), because the stored form of a rule verdict
is a JSONB column."""

import html
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Self
from uuid import UUID

from upmovies.link.retrieval.index import IndexedFilm
from upmovies.link.retrieval.normalize import significant_tokens
from upmovies.link.retrieval.select import CandidateSet

RuleOutcome = Literal["link", "reject", "undecided"]

RULE_QUOTED_TITLE_PERSON = "quoted-title+person"
RULE_NO_CREDIBLE_MENTION = "no-credible-mention"
RULE_NO_CANDIDATES = "no-candidates"
# No rule fired: the story is undecided.
RULE_NONE = "none"

# The news-value vetoes on a rule link.
NEWS_SPEECH = "speech"
NEWS_COVERAGE = "coverage"

_NEWS_VETOES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        NEWS_SPEECH,
        re.compile(
            r"\b(?:says?|said|talks?|teases?|explains?|admits?|recalls?|thinks?|calls|hopes|"
            r"reflects?|opens up|speaks?|addresses|responds?|reacts?|praises?|slams?|"
            r"defends?|jokes?|insists?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        NEWS_COVERAGE,
        re.compile(
            r"\b(?:review|red carpet|photos|box office|ranked|rotten tomatoes|streaming|"
            r"interview|podcast|retrospective|gala|tribute|honorees?|lineup|in brief|dies|"
            r"obituary)\b",
            re.IGNORECASE,
        ),
    ),
)

# How `build_candidate_index` joins a film's directors into `IndexedFilm.director`.
_DIRECTOR_SEPARATOR = ", "

# Words a placeholder title uses for what kind of film it is, not which film.
_PLACEHOLDER_KIND_WORDS = frozenset(
    {
        "untitled", "film", "movie", "sequel", "prequel", "project", "biopic", "adaptation",
        "remake", "reboot", "spinoff", "spin", "off", "feature", "documentary", "series",
        "event", "crossover", "short", "new", "next", "live", "action", "animated", "sci",
        "fi", "thriller", "comedy", "horror", "drama", "musical", "international", "crime",
        "historical", "survival", "fairy", "tale", "zombie", "christmas", "holiday",
        "romantic", "romance", "family", "war", "western", "fantasy", "superhero",
        "psychological", "supernatural", "sports", "music", "dance", "heist", "period",
        "adventure", "mystery",
    }
)  # fmt: skip

# Nouns that, right after a title word, say the word names a film. Singular only: "Best
# Movies" is a list, not a film called "Best".
_FILM_NOUNS = frozenset(
    {
        "movie", "film", "reboot", "remake", "sequel", "prequel", "trailer", "teaser",
        "franchise", "adaptation", "spinoff", "biopic", "footage", "poster",
    }
)  # fmt: skip

# Capitalized in any sentence, so their case says nothing about a title.
_CALENDAR_WORDS = frozenset(
    {
        "january", "february", "march", "april", "may", "june", "july", "august",
        "september", "october", "november", "december", "monday", "tuesday", "wednesday",
        "thursday", "friday", "saturday", "sunday",
    }
)  # fmt: skip

# A capitalized article before a word ("The Rescue") does not make it part of a longer name.
_ARTICLES = frozenset({"the", "a", "an"})

# A quoted span, one pattern per quote style. Curly single quotes double as apostrophes, so
# a ’ followed by a letter stays inside the span ("‘Traveller’s Hell’").
_QUOTED_RES = (
    re.compile(r"(?<!\w)‘((?:[^‘’]|’(?=\w))+)’(?!\w)"),
    re.compile(r"(?<!\w)“([^“”]+)”"),
    re.compile(r'(?<!\w)"([^"]+)"'),
    re.compile(r"(?<!\w)'((?:[^']|'(?=\w))+)'(?!\w)"),
)

_TAG_RE = re.compile(r"<[^>]+>")
# A word as written, keeping an apostrophe inside it ("Marvel's").
_WORD_RE = re.compile(r"\w+(?:[’']\w+)*")
# A word as written, keeping hyphens too, for reading its case ("X-Men").
_CASED_WORD_RE = re.compile(r"[\w’'-]+")
_POSSESSIVE_RE = re.compile(r"[’']s$", re.IGNORECASE)


@dataclass(frozen=True)
class RuleVerdict:
    """The rule's answer for one story, with the rule that fired and its evidence."""

    outcome: RuleOutcome
    film_id: UUID | None  # set only when outcome == "link"
    rule: str
    evidence: dict[str, Any] = field(default_factory=dict)


def as_record(verdict: RuleVerdict) -> dict[str, Any]:
    """The verdict as `news.story.link_rule` stores it (rule-verdicts spec §4.8)."""
    return {
        "outcome": verdict.outcome,
        "film_id": str(verdict.film_id) if verdict.film_id is not None else None,
        "rule": verdict.rule,
        "evidence": verdict.evidence,
    }


# --- The story, read once --------------------------------------------------------------


def _clean(text: str) -> str:
    """The text with HTML tags removed and entities decoded: the dek is the feed's summary
    as it came, so `&#8216;Weapons&#8217;` is a quoted title."""
    return html.unescape(_TAG_RE.sub(" ", text))


@dataclass(frozen=True)
class _Text:
    """One of the two texts the rule reads, in the forms its matchers need."""

    raw: str
    tokens: tuple[str, ...]
    quoted: tuple[tuple[str, ...], ...]

    @classmethod
    def read(cls, text: str) -> Self:
        raw = _clean(text)
        quoted = tuple(
            tuple(significant_tokens(span)) for rx in _QUOTED_RES for span in rx.findall(raw)
        )
        tokens = tuple(significant_tokens(html.unescape(text)))
        return cls(raw=raw, tokens=tokens, quoted=quoted)


@dataclass(frozen=True)
class _Story:
    headline: _Text
    dek: _Text

    @property
    def texts(self) -> tuple[_Text, _Text]:
        return (self.headline, self.dek)


# --- Matchers ------------------------------------------------------------------------------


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


def _runs(story: _Story, tokens: Sequence[str]) -> bool:
    return any(_contains_run(text.tokens, tokens) for text in story.texts)


def _first_match(
    texts: Sequence[Sequence[str]], phrases: Iterable[tuple[str, Sequence[str]]]
) -> str | None:
    """The first phrase (as written) whose tokens run contiguously in one of `texts`."""
    for phrase, tokens in phrases:
        if any(_contains_run(text, tokens) for text in texts):
            return phrase
    return None


def _person_match(film: IndexedFilm, texts: Sequence[Sequence[str]]) -> str | None:
    directors = film.director.split(_DIRECTOR_SEPARATOR) if film.director else []
    people = (*directors, *film.cast)
    return _first_match(texts, ((name, significant_tokens(name)) for name in people))


def _is_quoted(story: _Story, tokens: Sequence[str]) -> bool:
    """True when a quoted span is these tokens, or these and one more.

    The one more is a word a trade paper's spelling of the title carries and the catalog's
    does not: ‘Dune Prophecy’ quotes *Dune*. The run must still be contiguous, and a sequel
    number is never one of the tokens, so ‘The Inbetweeners’ quotes *The Inbetweeners 3*
    exactly."""
    return any(
        _contains_run(span, tokens) and len(span) <= len(tokens) + 1
        for text in story.texts
        for span in text.quoted
    )


def _title_words(title: str) -> list[str]:
    """A title's words as written, lowercased, without a leading article or a bare sequel
    number: a story calls *The Batman 2* "the next Batman movie"."""
    words = [w.lower() for w in _WORD_RE.findall(title)]
    words = [w for w in words if not w.isdigit()] or words
    return words[1:] if len(words) > 1 and words[0] in _ARTICLES else words


def _is_cued(story: _Story, title: str) -> bool:
    """True when the title appears as written with a film noun after it or a capitalized
    possessive before it: "Narnia Movie", "Tangled Live-Action Remake", "Marvel's X-Men".

    Its first word must be capitalized where it appears, so "the best movie" does not cue
    the title "Best"."""
    wanted = _title_words(title)
    width = len(wanted)
    for text in story.texts:
        words = _WORD_RE.findall(text.raw)
        lowered = [_POSSESSIVE_RE.sub("", w.lower()) for w in words]
        for start in range(len(words) - width + 1):
            if lowered[start : start + width] != wanted:
                continue
            if not any(ch.isupper() for ch in words[start]):
                continue
            after = lowered[start + width : start + width + 2]
            if after[:1] and after[0] in _FILM_NOUNS:
                return True
            if after == ["live", "action"]:
                return True
            before = words[start - 1] if start > 0 else ""
            if _POSSESSIVE_RE.search(before) and before[:1].isupper():
                return True
    return False


def _stands_alone_capitalized(dek: _Text, token: str) -> bool:
    """True when the dek has `token` as a capitalized word with no capitalized neighbour.

    The dek is sentence case, so a capitalized word there is a name. A neighbour that is
    capitalized too makes it part of a longer one ("Stephen King", "Black Rabbit"), unless
    the neighbour is an article before it or a possessive ("Marvel's X-Men"), or a mark
    stands between them ("the film, Clayface, ..."). A month or weekday is capitalized in
    any sentence and never counts."""
    if token in _CALENDAR_WORDS:
        return False
    words = list(_CASED_WORD_RE.finditer(dek.raw))

    def joined(left: re.Match[str], right: re.Match[str]) -> bool:
        return dek.raw[left.end() : right.start()].strip() == ""

    for i, match in enumerate(words):
        word = match.group()
        if not word[:1].isupper() or significant_tokens(word) != [token]:
            continue
        if i > 0 and joined(words[i - 1], match):
            before = words[i - 1].group()
            if (
                before[:1].isupper()
                and before.lower() not in _ARTICLES
                and not _POSSESSIVE_RE.search(before)
            ):
                continue
        if i + 1 < len(words) and joined(match, words[i + 1]):
            if words[i + 1].group()[:1].isupper() and not _POSSESSIVE_RE.search(word):
                continue
        return True
    return False


@dataclass(frozen=True)
class _Mentions:
    """What the story says of one candidate, or None for each kind it does not say.

    Titles and the franchise are recorded as the catalog writes them, the person as the
    credit names them, and the placeholder as the significant tokens of its name."""

    title: str | None = None
    quoted: str | None = None
    title_word: str | None = None
    placeholder: str | None = None
    franchise: str | None = None
    person: str | None = None
    # A one-token title in the story with neither cue nor capital: found, and discounted.
    bare_word: str | None = None

    @property
    def credible(self) -> bool:
        return any(
            (self.title, self.quoted, self.title_word, self.placeholder, self.franchise)
        ) or bool(self.person)

    def as_evidence(self) -> dict[str, str]:
        kinds = (
            ("title", self.title),
            ("quoted", self.quoted),
            ("title_word", self.title_word),
            ("placeholder", self.placeholder),
            ("franchise", self.franchise),
            ("person", self.person),
            ("bare_word", self.bare_word),
        )
        return {kind: phrase for kind, phrase in kinds if phrase}


def _placeholder_name(film: IndexedFilm, story: _Story) -> str | None:
    """The name inside a placeholder title, when the story mentions it credibly."""
    if not film.is_placeholder:
        return None
    name = [w for w in significant_tokens(film.title) if w not in _PLACEHOLDER_KIND_WORDS]
    if not _runs(story, name):
        return None
    if len(name) >= 2 or _is_quoted(story, name) or _is_cued(story, name[0]):
        return " ".join(name)
    return None


def _franchise(film: IndexedFilm, story: _Story) -> str | None:
    """The part of a title before its colon, of two or more tokens, when the story has it."""
    for title in film.titles:
        head, colon, _ = title.text.partition(":")
        if colon and len(tokens := significant_tokens(head)) >= 2 and _runs(story, tokens):
            return head.strip()
    return None


def _mentions(film: IndexedFilm, story: _Story) -> _Mentions:
    title = quoted = title_word = bare_word = None
    for searchable in film.titles:
        tokens = searchable.tokens
        if not _runs(story, tokens):
            continue
        is_quoted = _is_quoted(story, tokens)
        if is_quoted:
            quoted = quoted or searchable.text
        if len(tokens) >= 2:
            title = title or searchable.text
        elif is_quoted:
            continue
        elif len(tokens) == 1 and (
            _is_cued(story, searchable.text) or _stands_alone_capitalized(story.dek, tokens[0])
        ):
            title_word = title_word or searchable.text
        else:
            bare_word = bare_word or searchable.text
    return _Mentions(
        title=title,
        quoted=quoted,
        title_word=title_word,
        placeholder=_placeholder_name(film, story),
        franchise=_franchise(film, story),
        person=_person_match(film, [t.tokens for t in story.texts]),
        bare_word=bare_word,
    )


def _news_veto(headline: _Text) -> str | None:
    """The name of the first news-value veto the headline trips, or None."""
    return next((name for name, rx in _NEWS_VETOES if rx.search(headline.raw)), None)


# --- The rule ------------------------------------------------------------------------------


def decide(headline: str, dek: str, candidates: CandidateSet) -> RuleVerdict:
    """The rule verdict for a story: a rule link, a rule rejection, or undecided."""
    offered = [c.film for c in candidates.candidates]
    if not offered:
        return RuleVerdict(outcome="reject", film_id=None, rule=RULE_NO_CANDIDATES)

    story = _Story(headline=_Text.read(headline), dek=_Text.read(dek))
    found = [(film, _mentions(film, story)) for film in offered]

    quoted = [(film, m) for film, m in found if m.quoted]
    veto = None
    if len(quoted) == 1 and quoted[0][1].person:
        film, mentions = quoted[0]
        veto = _news_veto(story.headline)
        if veto is None:
            return RuleVerdict(
                outcome="link",
                film_id=film.film_id,
                rule=RULE_QUOTED_TITLE_PERSON,
                evidence={"title": mentions.quoted, "person": mentions.person},
            )

    if not any(m.credible for _, m in found):
        # The evidence for a rejection is what was searched, and what was found and
        # discounted: one-token titles the story has only as a common word.
        return RuleVerdict(
            outcome="reject",
            film_id=None,
            rule=RULE_NO_CREDIBLE_MENTION,
            evidence={
                "candidates": len(offered),
                "discounted": [
                    {"film_id": str(film.film_id), "title": m.bare_word}
                    for film, m in found
                    if m.bare_word
                ],
            },
        )

    evidence: dict[str, Any] = {
        "mentions": [
            {"film_id": str(film.film_id), **m.as_evidence()} for film, m in found if m.credible
        ],
    }
    if veto is not None:
        evidence["news_value"] = veto
    return RuleVerdict(outcome="undecided", film_id=None, rule=RULE_NONE, evidence=evidence)
