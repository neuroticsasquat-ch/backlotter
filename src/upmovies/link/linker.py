"""Stage 1 link service: classify a batch of stories against a set of tracked films and
apply the confidence floor, mutating each Story's link state in place. The caller owns the
session/commit. The LLM client is injected (Completer) so this is unit-testable with a fake.

**One request shape.** `build_retrieval_link_request` sends each story its own retrieved
candidate list and takes back an index into that story's list. The roster shape it replaced
— the whole active catalog as one cached prefix, answered with a global index — was deleted
at M4 (NEU-1004) once the cutover held; with it went the last prefix in production large
enough for any provider to cache (spec §5.5)."""

import json
import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID

from upmovies.link.retrieval.render import render_candidates
from upmovies.link.retrieval.select import CandidateSet
from upmovies.link.rule import RULE_NO_CANDIDATES, RuleVerdict, as_record
from upmovies.llm.types import CallLog, Completer, Prompt
from upmovies.news.models import Story

log = logging.getLogger(__name__)

# The note on a story the model was asked about and returned no answer for. Still the model's
# verdict on `link_decided_by`, but not a judgement, so rule-verdict agreement leaves it out.
NO_DECISION_NOTE = "no-decision"

# The note family of a rule rejection the model never saw (`LINK_RULE_REJECT_MODE=on`):
# `rule-reject:<rule name>`, e.g. `rule-reject:no-credible-mention`.
RULE_REJECT_NOTE = "rule-reject"

# The note on a classifier rejection (NEU-3047, D-3047.8): the news-value classifier, a trained
# pre-model step, scored the story under its cut-off, and no link call saw it.
CLASSIFIER_REJECT_NOTE = "news-classifier"

# The link call's rejection notes, as `_answer` writes them, and the `not-news` family's stem
# (`not-news` or `not-news:<category>`). The recheck reads them (NEU-3057, `link/recheck.py`):
# a rejection with one of these notes is the link call's own, where the cluster stage, the rule,
# the classifier and a manual unlink each write a note of their own.
NOT_NEWS_NOTE = "not-news"
LINK_CALL_REJECTION_NOTES = frozenset(
    {"below-floor", "out-of-list", "mention", "no-match", NOT_NEWS_NOTE, NO_DECISION_NOTE}
)

_SUMMARY_MAX = 500
_MAX_TOKENS = 2048
_NOT_NEWS_CATEGORIES = {"reaction", "roundup", "streaming-move", "interview-quote", "downstream"}

_RETRIEVAL_HEADER = """You are an entity-linking classifier for an upcoming-movies tracker.

You are given a batch of news stories (each an id, headline, and short dek). Each story \
carries its OWN numbered list of candidate tracked films: the lists differ from story to \
story, and candidate 1 in one story's list is a DIFFERENT film from candidate 1 in \
another's. For every story, decide whether it is primarily ABOUT exactly one of the films \
in that story's candidate list. A story's candidates are the only tracked films available \
to it — never answer with an index that story does not offer. Each candidate carries its \
director, top-billed cast, and collection alongside its title, year, genres and overview: \
use ALL of them to separate a candidate from a same-franchise film that is not tracked \
here. A shared title stem is not a match; a shared director or lead is not a match either.

The candidate list is a LEXICAL PREFILTER, not a shortlist of likely answers. A film appears \
in it only because its title shares a word with the headline or dek, which is not evidence \
that the story is about it — a story about an untracked film will still be handed the \
tracked films whose titles happen to overlap it, and a story that merely lists a candidate \
among others will still be handed it. Being offered a candidate is never itself a reason to \
pick one. Classify by the rules below exactly as you would if the entire catalog were in \
front of you rather than this short list."""

# The classification rules were shared verbatim by both prompts, rendered with the term
# each path used for the set of tracked films it showed. Deleting the roster path leaves one
# caller, but the template stays: these ~1.4k tokens of prose are load-bearing — the
# franchise traps are the counterweight to the precision cost of narrowing the candidate set
# (spec §4.3) — and they are the exact text every gate-#3 measurement was taken against.
# Folding the terms into the prose by hand would be an unmeasured edit to a measured prompt
# for no behavioural gain.
#
# `_CLASSIFICATION_RULES` is a `str.format` template: any literal brace added to it must be
# doubled (`{{`, `}}`) or the render below raises at import time. The JSON examples live in
# `_RETRIEVAL_TAIL` for exactly that reason — that is a plain string.
_RETRIEVAL_TERMS = {
    "exact_film": "the exact candidate film",
    "only_candidate": "the only candidate offered",
    "in_the_set": "among the story's candidates",
}

_CLASSIFICATION_RULES = """Definitions:
- "about": the story announces or confirms something NEW about exactly one tracked film's \
production — casting, a filming start/wrap/status change, a trailer or teaser, a release \
date set or moved, a major creative/production change (director, studio, format), or a \
release-affecting distribution deal.
- "not-news": the story is primarily about a tracked film but announces nothing new about \
its production. Do NOT link these. Core test: if it reports no NEW production fact, it is \
not-news even when it is unmistakably about the film. Examples: cast/crew enthusiasm, \
praise, or fan and social-media reactions; interview color about working on the project — \
headlines where a cast member "teases", "reacts to", or "opens up on" the film, says they \
"can't wait" or are "excited for" it, or anything framed as "ahead of its release"; \
"everything we know so far" roundups and aggregators with no new information; talent \
comments on plot points that are not a formal announcement; streaming-platform or \
catalogue moves of an existing title; and any story whose news value is entirely \
downstream of an earlier beat. Aspirational or "wishlist" casting is also not-news: a \
story where talent expresses a desire, hope, or campaign for a role they do not currently \
hold — they "want to play", "would love to play", "hope to play", are "gunning for", \
"eyeing", or "fan-cast" in a part — reports no production fact and is not-news (category \
"interview-quote") EVEN WHEN it names the exact film and character. A real casting beat \
reports that a deal closed or the studio/filmmakers confirmed the actor ("has been cast", \
"joins the cast", "has signed on", or trade-reported "in talks") — an actor merely saying \
they want the role is not that. \
A story that re-reports an already-known casting, role, or other prior beat through a \
milestone, "debut", celebrity-family, or human-interest angle — adding no NEW trade-confirmed \
development — is also not-news (category "downstream"): a fresh publication date does not make \
it new. Use `as_of_date` to reason about whether a beat is genuinely recent or re-circulated \
old news.
A periodic release-calendar listicle — a "This Week's" / "This Month's" (OTT &) movie \
releases post, an "Upcoming <month> releases" roundup, or any multi-film list where a \
tracked film appears as one entry among many — is not-news (category "roundup") EVEN WHEN \
it states a release date: a calendar listicle restating a film's already-scheduled date is \
not a release-date announcement. Use `as_of_date` — a date the film already holds, at or \
near today, is not a new development.
- "mention": the film is only referenced in passing (an aside, a list, a comparison, or \
an actor's other project). Mentions are NOT links.
- "no-match": the story is not about any tracked film. Most stories are no-match — \
unrelated TV, games, sports, obituaries, or already-released films. Returning no-match is \
expected and correct.

Be strict about same-titled / substring traps: the tracked film "Runner" is not \
"showrunner" or "Blade Runner". Use the year, original title, genres, and overview to \
disambiguate.

Be strict about franchise-generic casting/announcement traps: a story that refers to a \
franchise only generically — "the next Batman", "a new Spider-Man", "the next James Bond" — \
is NOT necessarily about the tracked film that happens to share that franchise. Studios run \
multiple films per franchise, and many are not tracked here. Link such a story only when it \
unambiguously identifies {exact_film} (its distinct subtitle, year, or director). \
When {only_candidate} is a DIFFERENT entry in the same franchise, return no-match — \
do not force a nearest-match. \
This includes a distinct, NAMED sibling film — a spin-off, sequel, prequel, or origin/\
companion film ("a Shrek spin-off", "the Donkey origin movie", "an untitled sequel") — that \
is a DIFFERENT entry in a tracked film's franchise and is not itself tracked {in_the_set}. \
Return no-match for it EVEN WHEN the story states a release date: a spin-off's or sequel's \
own date is not the tracked film's date. Link only when the story unambiguously identifies \
{exact_film} (its distinct subtitle, year, or director).

This franchise trap runs in BOTH directions. A story about an EARLIER or ORIGINAL film in a \
franchise — the first film, when only its sequel or continuation is tracked here — is NOT \
about the tracked sequel merely because they share a title stem (a story about "The \
Housemaid" is not about the tracked "The Housemaid's Secret") or share a lead actor. A \
trailer, review, or release for the original film is that film's own beat, not the sequel's. \
Link to the tracked sequel only when the story unambiguously identifies IT — its distinct \
subtitle, its year, or a detail unique to it; a shared franchise title stem plus a shared \
star is NOT enough. When the story's real subject is the original/parent film and only the \
sequel is tracked, return no-match (or "mention" if the tracked sequel is named only in \
passing).

Be strict about other-film developments that only name a tracked film as context: a story \
whose actual subject is a DIFFERENT film — its release-date move, casting, delay, or \
box-office plan — is NOT "about" a tracked film merely because that film is named as a \
scheduling comparison or reference point (e.g. "Film X shifted its release to avoid clashing \
with [tracked film]" is about Film X). Return "mention" for the tracked film. Classify \
"about" only when the NEW development belongs to the tracked film itself.

Be strict about medium/project mismatches: a story about a DIFFERENT production sharing the \
same characters, setting, or franchise name — a spin-off TV series, an animated series, a \
video game, a stage adaptation, or any project in a different medium — is NOT about the \
tracked film merely because it names the same characters or franchise. A character's casting \
or appearance in a TV series, game, or other adjacent project is not a casting fact about the \
tracked FILM. Return "no-match" for it (or "mention" if the tracked film is named only in \
passing) unless the story also reports a new production fact about the film itself."""

_RETRIEVAL_TAIL = """\
The input is a JSON object `{"as_of_date": <YYYY-MM-DD>, "stories": [...]}`. `as_of_date` is \
the date this run executed (UTC); treat it as "today" when judging how recent or stale a \
story is. Each story object carries its `id`, `title`, `summary`, and its own `candidates` \
list; every candidate has an `n` and the details of one tracked film. Classify every story \
in `stories`.

Return ONLY a JSON array — no prose, no markdown — one object per input story, using the \
story's id:
[{"id": "<story id>", "film": <an "n" from that story's candidate list, or null>, \
"confidence": <0.0-1.0>, "reason": "about" | "mention" | "no-match" | "not-news", \
"category": "reaction" | "roundup" | "streaming-move" | "interview-quote" | "downstream" | \
null}]

"film" MUST be an "n" that appears in that story's candidate list, or null. Candidates are \
numbered independently per story, so a number taken from another story's list — or invented \
— names no film and will be discarded.

"confidence" is your probability that the story is about that exact candidate film (0.0 for \
mention/no-match/not-news). "category" labels why a "not-news" story was excluded (null \
otherwise)."""

_RETRIEVAL_INSTRUCTIONS = (
    f"{_RETRIEVAL_HEADER}\n\n{_CLASSIFICATION_RULES.format(**_RETRIEVAL_TERMS)}\n\n"
    f"{_RETRIEVAL_TAIL}"
)

# The identity link prompt of `LINK_ARRANGEMENT=identity>cluster-news` (NEU-3047, D-3047.10):
# production's instructions with the "about" definition stripped of news value and "not-news"
# removed, so the link call judges which film and never whether it is news; the cluster call
# judges that (`cluster.CLUSTER_NEWS_INSTRUCTIONS`). Everything else, the franchise and medium
# traps above all, is production's text. Moved here unchanged from the NEU-3031 harness, which
# now imports it: a unit test pins its checksum to the hold-out's (`0e61878b2b44d675`), so an
# edit is a new arrangement nobody scored.
_FUSED_DEFINITIONS = _RETRIEVAL_INSTRUCTIONS[
    _RETRIEVAL_INSTRUCTIONS.index("Definitions:") : _RETRIEVAL_INSTRUCTIONS.index('- "mention":')
]
IDENTITY_LINK_INSTRUCTIONS = _RETRIEVAL_INSTRUCTIONS.replace(
    _FUSED_DEFINITIONS,
    'Definitions:\n- "about": the story is primarily about exactly one tracked film, WHATEVER its '
    "news value. A reaction piece, an interview, a roundup or a re-report centred on one film is "
    'still about it. News value is judged elsewhere: this call never answers "not-news".\n',
)

# What `news.story.link_basis` records on a story the link call linked (D-3047.9): an identity
# link, or the fused identity-and-news verdict of `today`.
LINK_BASIS_IDENTITY = "identity"
LINK_BASIS_FUSED = "identity+news"


@dataclass
class BatchLinkResult:
    linked: int
    rejected: int


@dataclass(frozen=True)
class StoryCandidates:
    """A story paired with the films retrieval offers for it.

    The two travel together from selection through to the request and, at NEU-999, through
    to resolving the reply's index back to a film — carrying them apart would let a story be
    scored against one candidate set and answered against another."""

    story: Story
    candidates: CandidateSet


def story_dek(story: Story) -> str:
    """The short summary shown to the classifier beside a story's headline.

    Public because candidate retrieval scores the same two fields (spec §4.1): retrieving
    against a wider or narrower text than the one the classifier reads would score a path
    that does not ship."""
    if not isinstance(story.raw, dict):
        return ""
    return str(story.raw.get("summary", ""))[:_SUMMARY_MAX]


def _story_object(story: Story) -> dict[str, str]:
    """The story fields the request builder sends — retrieval scores the same headline and
    dek the classifier reads (see `story_dek`)."""
    return {"id": str(story.id), "title": story.title, "summary": story_dek(story)}


def _extract_json_array(text: str) -> str:
    """Pull the JSON array out of a response that may be wrapped in prose/markdown fences."""
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return text
    return text[start : end + 1]


def build_retrieval_link_request(
    batch: Sequence[StoryCandidates],
    run_date: date,
    *,
    instructions: str = _RETRIEVAL_INSTRUCTIONS,
) -> Prompt:
    """The instructions-only stable prefix + a story payload carrying per-story candidates.

    Batches survive the rewrite — they still amortize the instruction block over 20 stories —
    but the catalog leaves the prefix entirely, which is the point of the whole project: the
    prefix stopped scaling with catalog size, so it stops threatening the 200k context ceiling
    when the undated-film expansion multiplies that catalog (spec §4.2).

    Whether the prefix is *cached* is no longer decided here. What remains is ~1.5k tokens,
    below Haiku 4.5's 4096-token floor, so no provider will cache it today — but that is a
    fact about the provider, not about this request, and `Prompt` is where the distinction
    now lives (spec §5.1).

    `instructions` is `IDENTITY_LINK_INSTRUCTIONS` under `identity>cluster-news` (NEU-3047); the
    payload is the same either way.
    """
    for entry in batch:
        # A zero-candidate story is rejected without a model call (ADR-0009), so one
        # reaching here is a wiring bug upstream. Sending an empty list would be worse than
        # useless: it asks the model to choose from nothing, and every index it could reply
        # with would be out of list.
        if entry.candidates.is_empty:
            raise ValueError(f"story {entry.story.id} has no candidates and must not be sent")
    payload = {
        "as_of_date": run_date.isoformat(),
        "stories": [
            {**_story_object(entry.story), "candidates": render_candidates(entry.candidates)}
            for entry in batch
        ],
    }
    # `ensure_ascii=False` because candidates carry titles the roster prefix used to send as
    # plain text. Escaped, one CJK or Cyrillic character costs six, and `original_title` is
    # rendered precisely when it *differs* from the title — i.e. exactly the non-Latin case.
    # That would blow the ~320 tok/story the rendering was costed at (spec §4.3) on the
    # stories that can least afford it, and hand the model `\uXXXX` runs to disambiguate on.
    return Prompt(
        stable_prefix=instructions,
        user=json.dumps(payload, ensure_ascii=False),
        max_tokens=_MAX_TOKENS,
    )


@dataclass(frozen=True)
class _FilmChoice:
    """What one decision's `film` field resolved to, and whether it named nothing.

    `out_of_list` is what separates *the model chose no film* — the answer the prompt asks
    for most often — from *the model named a number that indexes nothing here*. Only a
    story-local candidate list can tell those apart: under the deleted global roster every
    index the model could plausibly return resolved to some film, so there was no such reply
    to distinguish."""

    film_id: UUID | None = None
    out_of_list: bool = False


@dataclass(frozen=True)
class _ModelAnswer:
    """The model's verdict on one story, before it is written anywhere: the film it linked the
    story to, or None for a rejection, with the link's confidence and the rejection's note."""

    film_id: UUID | None = None
    confidence: float | None = None
    note: str | None = None


def _answer(decision: dict, choice: _FilmChoice, floor: float) -> _ModelAnswer:
    """One decision, resolved and floored. The note vocabulary lives here once, because
    downstream stages, `link_note` queries and the audit sample all read it."""
    reason = decision.get("reason")
    try:
        confidence = float(decision.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    if reason == "about" and choice.film_id is not None and confidence >= floor:
        return _ModelAnswer(film_id=choice.film_id, confidence=confidence)
    if reason == "about" and choice.film_id is not None and confidence < floor:
        return _ModelAnswer(note="below-floor")
    if reason == "about" and choice.out_of_list:
        # Its own note rather than `no-match`: the model did not reach a verdict of "no
        # tracked film", it answered with a number naming none of the films this story
        # offered. Folding the two together would hide a numbering regression inside the
        # ordinary majority outcome — in the one stage where a lost story is lost for good.
        return _ModelAnswer(note="out-of-list")
    if reason == "mention":
        return _ModelAnswer(note="mention")
    if reason == "not-news":
        category = decision.get("category")
        return _ModelAnswer(
            note=f"{NOT_NEWS_NOTE}:{category}"
            if category in _NOT_NEWS_CATEGORIES
            else NOT_NEWS_NOTE
        )
    return _ModelAnswer(note="no-match")


def _write_model_verdict(story: Story, answer: _ModelAnswer, now: datetime, basis: str) -> None:
    story.linked_at = now
    # A story the model was asked about and gave no answer for is still the model's verdict,
    # not a rule's.
    story.link_decided_by = "model"
    story.film_id = answer.film_id
    story.link_confidence = answer.confidence
    story.link_note = answer.note
    story.link_status = "linked" if answer.film_id is not None else "rejected"
    story.link_basis = basis if answer.film_id is not None else None


def _write_audit(story: Story, answer: _ModelAnswer) -> None:
    """Store the model's answer on an audited rule rejection (rule-verdicts spec §4.9). The
    rule verdict stands: no other column changes. Reassigned rather than mutated in place, so
    the JSONB change is seen and flushed.

    `outcome` is None when the model gave no answer (`note` is `no-decision`): it did not judge
    the story, so a reader going by `outcome` alone must not see a rejection that agrees."""
    if answer.film_id is not None:
        outcome: str | None = "link"
    elif answer.note == NO_DECISION_NOTE:
        outcome = None
    else:
        outcome = "reject"
    story.link_rule = {
        **(story.link_rule or {}),
        "audit": {
            "outcome": outcome,
            "film_id": str(answer.film_id) if answer.film_id is not None else None,
            "note": answer.note,
        },
    }


def apply_retrieval_link_decisions(
    *,
    raw: str,
    batch: Sequence[StoryCandidates],
    floor: float,
    audited: Collection[UUID] = frozenset(),
    basis: str = LINK_BASIS_FUSED,
) -> BatchLinkResult:
    """Apply the classifier's JSON decisions to each Story in place: resolve each reply's
    `film` against **that story's own candidate list**, apply the floor, and stamp the note.

    Each story is answered against the candidate set it was scored and sent with — the two
    travel together in `StoryCandidates` precisely so they cannot be paired up wrongly here.
    An index outside a story's list is **rejected, not coerced**: numbering restarts per
    story, so a number valid in a neighbour's list names nothing here, and quietly linking
    to the nearest candidate would turn a defective reply into a confident wrong link.

    A story in `audited` is a rule rejection sent as the audit sample (NEU-2957). Its answer
    goes to `link_rule.audit` alone, and it is in neither count returned: its verdict is the
    rule's, already written and counted.

    `basis` is what a link records in `link_basis`: `identity` when the call was the identity
    link call (NEU-3047), so the cluster stage judges the story's news value."""
    decisions = json.loads(_extract_json_array(raw))  # raises on un-parseable output

    candidates_by_story = {str(entry.story.id): entry.candidates for entry in batch}

    def choose(story: Story, index: object) -> _FilmChoice:
        if index is None:
            return _FilmChoice()
        film_id = candidates_by_story[str(story.id)].film_id_for_index(index)
        return _FilmChoice(film_id=film_id, out_of_list=film_id is None)

    by_id = {str(entry.story.id): entry.story for entry in batch}
    audited_ids = {str(story_id) for story_id in audited}
    now = datetime.now(UTC)
    answers: dict[str, _ModelAnswer] = {}

    for decision in decisions:
        sid = str(decision.get("id"))
        story = by_id.get(sid)
        if story is None:
            continue
        answers[sid] = _answer(decision, choose(story, decision.get("film")), floor)

    linked = rejected = 0
    for sid, story in by_id.items():
        answer = answers.get(sid)
        if answer is None:
            log.warning("linker returned no decision for story %s", sid)
            answer = _ModelAnswer(note=NO_DECISION_NOTE)
        if sid in audited_ids:
            _write_audit(story, answer)
            continue
        _write_model_verdict(story, answer, now, basis)
        if answer.film_id is not None:
            linked += 1
        else:
            rejected += 1

    return BatchLinkResult(linked, rejected)


def reject_zero_candidate_stories(stories: Sequence[Story]) -> int:
    """Reject every story retrieval found nothing for, and return how many. No model call.

    The zero-candidate rejection (ADR-0009), and on the measured corpus the majority of the
    stage's workload. `no-candidates` is deliberately its own note rather than folded into
    `no-match`: it is the difference between *the classifier judged this story* and *the
    classifier never saw it*, which is what keeps stories lost to a retrieval bug queryable
    and re-runnable inside the recency window.

    The count is returned rather than folded into a `BatchLinkResult` because its caller
    must keep it out of `StageCounts.processed` — these stories were decided by a lexical
    rule, and letting them stand in for classifier output would switch off the total-failure
    guard on the repo's one lossy stage."""
    now = datetime.now(UTC)
    for story in stories:
        story.link_status = "rejected"
        story.film_id = None
        story.link_confidence = None
        story.link_note = "no-candidates"
        story.linked_at = now
        story.link_decided_by = "rule"
        story.link_rule = {"outcome": "reject", "rule": RULE_NO_CANDIDATES}
    return len(stories)


def apply_classifier_rejections(stories: Sequence[Story]) -> int:
    """Write each story as a **classifier rejection**, and return how many. No link call
    (NEU-3047, D-3047.8).

    A third decider beside the rule and the model: `link_decided_by = 'classifier'`, so rule
    health, `link_rule` and the link call's own rejection rate keep meaning what they did.
    `news_score` is written by the caller on every story the service scored.

    The count is kept out of `StageCounts.processed` by the caller, for the reason given on
    `reject_zero_candidate_stories`: a service that rejected everything must not stand in for
    link-call output."""
    now = datetime.now(UTC)
    for story in stories:
        story.link_status = "rejected"
        story.film_id = None
        story.link_confidence = None
        story.link_note = CLASSIFIER_REJECT_NOTE
        story.linked_at = now
        story.link_decided_by = "classifier"
        story.link_basis = None
    return len(stories)


def apply_rule_rejections(rejections: Sequence[tuple[Story, RuleVerdict]]) -> int:
    """Write each story the rule rejected as a **rule rejection**, and return how many. No
    model call (rule-verdicts spec §4.8, `LINK_RULE_REJECT_MODE=on`).

    `link_note` is `rule-reject:<rule name>`, so a rule rejection stays distinguishable from
    every model rejection, and from the zero-candidate one, in the same way `no-candidates` is.
    `link_confidence` is NULL: the rule has no probability to report, and the confidence floor
    applies to model verdicts only.

    The count is kept out of `StageCounts.processed` by the caller, for the reason given on
    `reject_zero_candidate_stories`."""
    now = datetime.now(UTC)
    for story, verdict in rejections:
        story.link_status = "rejected"
        story.film_id = None
        story.link_confidence = None
        story.link_note = f"{RULE_REJECT_NOTE}:{verdict.rule}"
        story.linked_at = now
        story.link_decided_by = "rule"
        story.link_rule = as_record(verdict)
    return len(rejections)


async def link_retrieval_story_batch(
    *,
    client: Completer,
    model: str,
    batch: Sequence[StoryCandidates],
    floor: float,
    run_date: date,
    calls: CallLog,
    audited: Collection[UUID] = frozenset(),
    identity: bool = False,
) -> BatchLinkResult:
    """One classifier call for one batch of stories and their candidate sets, recorded into
    `calls` — including the parse outcome, which `link` deliberately raises on rather than
    swallowing (spec §12).

    `audited` names the stories in `batch` that are rule rejections sent as the audit sample:
    the model judges them like any other, and its answer is stored under `link_rule.audit`
    without changing their verdict (`apply_retrieval_link_decisions`).

    `batch` carries only stories with candidates — a zero-candidate story is rejected by
    `reject_zero_candidate_stories` without ever reaching a model — so an empty batch here
    means the whole chunk was zero-candidate and there is nothing to ask about.

    `identity` makes it the identity link call of `identity>cluster-news` (NEU-3047): the
    identity instructions, and its links recorded as identity links."""
    if not batch:
        return BatchLinkResult(0, 0)
    prompt = build_retrieval_link_request(
        batch,
        run_date,
        instructions=IDENTITY_LINK_INSTRUCTIONS if identity else _RETRIEVAL_INSTRUCTIONS,
    )
    result = await client.complete_call(model=model, prompt=prompt, calls=calls)
    try:
        decisions = apply_retrieval_link_decisions(
            raw=result.text,
            batch=batch,
            floor=floor,
            audited=audited,
            basis=LINK_BASIS_IDENTITY if identity else LINK_BASIS_FUSED,
        )
    except Exception:
        # `apply_retrieval_link_decisions` does no I/O, so anything it raises is the model's
        # output being unusable — a bare JSONDecodeError when the reply isn't JSON, but
        # equally an AttributeError when it is JSON of the wrong shape. Recording only the
        # first would leave the second as a NULL, which reads as "no parse happened".
        calls.set_parse_ok(False)
        raise
    calls.set_parse_ok(True)
    return decisions
