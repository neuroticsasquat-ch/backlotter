"""Scoring and selection of a story's candidate films. Pure — no I/O.

Given a headline, a dek, and the index built once per run by `index.py`, this returns the
candidate set the model will be shown for that story: every film scoring at or above a
threshold **T**, capped at the **K** best.

**Scoring** is the fraction of a title's significant tokens present in the story text,
taken at the film's best title — primary, original, or alternative. The squash-fold grants
full credit when a title's folded form (of at least `SQUASH_FOLD_MIN_CHARS`) appears as a
substring of the folded story text; that is what reaches tracked "Nagabandham" from a
headline that writes "Naga Bandham", which shares no token with it (ADR-0008).

The fraction is taken over a title's **distinct** tokens. A title that repeats a word is
not twice as hard to match, and a list-based denominator would make it so.

**An empty result is a legitimate outcome**, not an error: it is a zero-candidate
rejection downstream — no model call, `link_note = 'no-candidates'` (ADR-0009). That path
is the majority of the stage's workload on the measured corpus, so the empty set is the
common case rather than the edge one.

**Ranking is plain, with one exception.** Order is score, then placeholder titles first,
then title, then id. Misses are mostly score-zero misses, so there is little for a more
elaborate ranker to recover; what the order has to be is *deterministic*, because the offline
harnesses record the rank the expected film landed at, and a rank that moved between runs for
no reason would be unreadable.

**The exception: placeholder titles go first among tied scores (NEU-2779).** Ties at the 0.5
floor are the bulk of every large set, so a floor-scoring film's rank inside one used to be its
place in the alphabet. "Untitled …" sorts near the end, so a placeholder title (540 in the
catalog, 527 undated) ranked at the bottom of whatever floor tie its headline drew, and fell
further as the catalog grew: *Untitled Daniels Event Film* went from rank 43 to rank 115 on a
3.6x catalog, and every pick past K=47 at NEU-2742 was a placeholder. Those are the announced,
unnamed films the undated-film expansion exists to admit, so the cap was cutting the films it
most needed to keep. A placeholder ranks first only among films with its own score, never above a
better score, and only the primary title counts (`IndexedFilm.is_placeholder`). Unlike the
ticket's sketch, the flag does not check that the placeholder's name is in the headline: that
needs a word list, and the unconditional flag loses no pick (see the measurement note).

Ranking by matched-token count was the other candidate, and it was measured: it brings the
deepest roster-era pick to rank 30, against 21 for placeholder-first, and leaves Bond picks
that match through the alternative title "Bond 26" at rank 47–49. Combining the two measured no
better than placeholder-first alone.

**The constants below are tuned, not assumed.** T was last re-derived at NEU-2742, the fourth
pass, after the cast tranche took the index to **9,765 active films**; K at NEU-2779, under the
placeholder-first order. The tuning record and the method are the *candidate-retrieval design
spec* §5.13–§5.16; the *undated-film discovery project spec* §7.2 is what made each retune a
ticket. The measurement notes are `docs/measurements/2026-12-04-neu-2742-retrieval-tuning-
{21d,45d}.md` and `docs/measurements/2026-12-04-neu-2779-placeholder-tie-break.md`.

**Recall is read off roster-era picks, against today's index, and checked against current
traffic.** Every link made since the 2026-08-08 cutover was authored by retrieval, so a window
ending today holds no independent verdict (NEU-1088 §3.4). `scripts/tune_retrieval.py --until
<cutover>` scores the picks made before it against the current catalog. Current traffic is what
saturation and set size are read from, and its picks are a truncation check: a link the model
made that now ranks past K would be lost to the cap.

- **K = 47 is the deepest pick in any window, rank 43, plus the named margin of 4.** Under
  placeholder-first the deepest roster-era pick is rank 21 (the Daniels pick), and the deepest
  current-traffic pick is rank 43, *Ocean's Fourteen*, a retitled sequel that loses the
  alphabet at the floor like the placeholders did. The roster-era rule alone would give K=25,
  which drops 4 of the last 45 days' 834 links. K=47 drops none in any of the four windows. Mean
  offered goes 59.8 → 40.9 against K=119 (−31% candidates, about −30% link input), and
  saturation is ~60%.
- **T = 0.5 stays, and the reason is no longer the cliff.** T=0.6 used to cost 18.4% of
  stories their candidates; on today's catalog it costs 2.3%. It is held because it drops every
  pick scoring the 0.5 floor, and those are the placeholder titles and retitled sequels the
  undated-film expansion exists to admit.

**Saturation is high by design now.** At K=47 about 60% of stories have more candidates than
the cap, and what the cap discards is coincidental floor-tie matches sorted behind the picks. The
soft tier (`retrieval/health.py`) is set above that reading as a drift alarm. The pick-rank tail
`scripts/tune_retrieval.py` prints is what says whether links are being lost. Earlier passes'
figures (T=0.34/K=10 placeholders, K=25, K=35 at NEU-1088, K=47 at NEU-1135, K=119 at NEU-2742)
are in the spec, not repeated here.
"""

from dataclasses import dataclass
from uuid import UUID

from upmovies.link.retrieval.index import CandidateIndex, IndexedFilm
from upmovies.link.retrieval.normalize import significant_tokens, squash_fold

# Tuned against production traffic — see the module docstring. `config.Settings` carries the
# same two values so they can be moved without a deploy; a test pins the pair together.
# T last re-derived at NEU-2742, K at NEU-2779 under the placeholder-first order.
DEFAULT_SCORE_THRESHOLD = 0.5
DEFAULT_CANDIDATE_LIMIT = 47


@dataclass(frozen=True)
class ScoredCandidate:
    """One film offered for a story, with the score that earned it its place.

    The whole `IndexedFilm` is carried, not just its id: it holds the display fields
    rendering needs, so no second round-trip to the catalog is required."""

    film: IndexedFilm
    score: float


@dataclass(frozen=True)
class CandidateSet:
    """A story's retrieval result: everything that cleared T, and the K actually offered.

    The full scored list is the stored state and `candidates` is a view onto it, rather
    than the two being carried side by side. That is what keeps cap saturation observable
    — the offered set alone cannot tell a story with exactly K matches from one with a
    hundred — and it means the type cannot be constructed into disagreeing with itself."""

    scored: tuple[ScoredCandidate, ...]
    limit: int

    @property
    def candidates(self) -> tuple[ScoredCandidate, ...]:
        """The films actually offered to the model, best-first — `scored` under the cap."""
        return self.scored[: self.limit]

    @property
    def is_empty(self) -> bool:
        """True when nothing was retrieved — a zero-candidate rejection (ADR-0009)."""
        return not self.scored

    @property
    def over_threshold(self) -> int:
        """How many films cleared the threshold, counted *before* the cap."""
        return len(self.scored)

    @property
    def saturated(self) -> bool:
        """True when the cap discarded a film that had cleared the threshold.

        The retrieval-health signal: a story whose candidate set is being truncated is
        one where the model may never see the right film, however well it scored."""
        return len(self.scored) > self.limit

    @property
    def film_ids(self) -> tuple[UUID, ...]:
        """The offered films, best-first — the set the model's reply indexes into."""
        return tuple(c.film.film_id for c in self.candidates)

    def film_id_for_index(self, index: object) -> UUID | None:
        """The film at 1-based `index` in *this story's* offered set, or None.

        Story-local where the deleted roster's index was global, which is why an
        out-of-list reply is expressible at all: numbering restarts at 1 per story, so a
        number that overruns this set names no film here even when it names one in another story's
        (spec §4.2). None is a rejection upstream, never a coercion to a neighbouring
        candidate — `link` is lossy, and a wrong link is worse than no link.

        `bool` is excluded explicitly: `True` is an `int` in Python and would otherwise
        resolve to the first candidate, turning a malformed reply into a confident link.
        The cap applies — a film the model was never shown must not be nameable."""
        if isinstance(index, bool) or not isinstance(index, int):
            return None
        if 1 <= index <= len(self.candidates):
            return self.candidates[index - 1].film.film_id
        return None

    def rank_of(self, film_id: UUID) -> int | None:
        """The 1-based position of `film_id` in the offered set, or None if not offered.

        Rank is a position in what the model was actually shown, so a film the cap
        discarded ranks nowhere even though it scored."""
        for rank, candidate in enumerate(self.candidates, start=1):
            if candidate.film.film_id == film_id:
                return rank
        return None

    def score_of(self, film_id: UUID) -> float | None:
        """The score of `film_id`, or None if it never cleared the threshold.

        Answers for films the cap discarded as well as for those offered — that pairing
        is what the recall harnesses need. An expected film with a score but no rank was
        lost to the cap; one with neither was a lexical miss, which is a different failure
        with a different fix (§3.1, §4.5)."""
        for candidate in self.scored:
            if candidate.film.film_id == film_id:
                return candidate.score
        return None


def score_film(film: IndexedFilm, story_tokens: frozenset[str], *, rescued: bool) -> float:
    """`film`'s score against a story: its best title's token fraction, or 1.0 if rescued.

    `rescued` is the squash-fold verdict, resolved once per story against the index's
    rescue folds rather than re-folded per film here — a fold match is full credit, so
    there is no better token score to look for once it holds."""
    if rescued:
        return 1.0
    best = 0.0
    for title in film.titles:
        distinct = frozenset(title.tokens)
        # A title tokenizing to nothing ("The A of") has no fraction to take. 0/0 is not
        # full credit — a title that says nothing must not match every story.
        if not distinct:
            continue
        best = max(best, len(distinct & story_tokens) / len(distinct))
    return best


def select_candidates(
    index: CandidateIndex,
    *,
    headline: str,
    dek: str | None = None,
    threshold: float = DEFAULT_SCORE_THRESHOLD,
    limit: int = DEFAULT_CANDIDATE_LIMIT,
) -> CandidateSet:
    """The candidate set for one story: films scoring ≥ `threshold`, best `limit` kept."""
    # Tokenization splits on word boundaries, so the fields are safe to join for it.
    story_tokens = frozenset(significant_tokens(f"{headline} {dek}" if dek else headline))
    # The fold is *not* safe to join: `squash_fold` strips whitespace, so folding the
    # joined text fuses the headline's last word onto the dek's first and invents a
    # substring that neither field contains — a headline ending "shot at night" beside a
    # dek opening "Watchmakers assemble" would rescue "Nightwatch" at full credit.
    # Folding each field on its own keeps every match inside one real run of text.
    story_folds = tuple(squash_fold(part) for part in (headline, dek) if part)

    # Both routes into the catalog, resolved once. The token index narrows to films
    # sharing a word with the story; the rescue folds catch the films that share none,
    # which is exactly the hole token overlap cannot see.
    rescued = {
        f.film_id
        for f in index.rescue_folds
        if any(f.folded in story_fold for story_fold in story_folds)
    }
    scorable_film_ids = index.films_for_tokens(story_tokens) | rescued

    scored: list[ScoredCandidate] = []
    for film_id in scorable_film_ids:
        film = index.film(film_id)
        if film is None:  # pragma: no cover — ids come from the index itself
            continue
        score = score_film(film, story_tokens, rescued=film_id in rescued)
        if score >= threshold:
            scored.append(ScoredCandidate(film=film, score=score))

    # Placeholder titles first among equal scores, then title and id, so the order never
    # depends on set iteration: the recall harnesses record ranks, and a rank that moves
    # between runs is unreadable. See the module docstring for why placeholders go first.
    scored.sort(
        key=lambda c: (-c.score, not c.film.is_placeholder, c.film.title, str(c.film.film_id))
    )
    return CandidateSet(scored=tuple(scored), limit=limit)
