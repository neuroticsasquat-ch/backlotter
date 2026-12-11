"""Scoring rule verdicts against model verdicts (rule-verdicts spec §4.3–4.5). Pure — no I/O.

Two scripts compare a **rule verdict** with the **model verdict** production acted on:
`scripts/measure_rule_verdicts.py` replays stories through the rule (M1), and
`scripts/score_rule_shadow.py` reads the rule verdicts the pipeline stored in shadow
(NEU-2954). Both read the model verdict off the stored columns, adjudicate it with the same
rulings, score it with the same six figures and write the same `disagreements.json`, so the
gate a shadow period is held to is the one M1 measured. That shared part lives here, once.

Nothing here reads the database or calls a model. The scripts own the reading."""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from upmovies.link.linker import RULE_REJECT_NOTE
from upmovies.link.retrieval.index import IndexedFilm
from upmovies.link.rule import RuleVerdict

Outcome = Literal["link", "reject"]

# --- The model verdict, read from the stored columns (spec §4.3) ---------------------------

# What the link stage writes when the model judged the story and declined it. `not-news`
# carries its category after a colon; a bare `not-news` is the model naming none it knows.
_MODEL_REJECTION_NOTES = frozenset({"no-match", "mention", "not-news", "below-floor"})

# The cluster stage rejects a story the model linked and nulls its `film_id`, so the row no
# longer says which film the model chose. A verdict with its film erased cannot be scored.
# The spec's table names four; `release-date-restated` and `release-date-uncorroborated` are
# written by the same release-date branch as `release-date-unchanged`.
_CLUSTER_STAGE_NOTES = frozenset(
    {
        "off-topic",
        "stale-stage",
        "release-date-unchanged",
        "release-date-restated",
        "release-date-uncorroborated",
        "casting-recorded",
    }
)

# An admin unlink (`link/moderation.py`) erases the model's film the same way, by hand.
ADMIN_UNLINK_NOTE = "manual-unlink"

# Rejections the model never made. `no-candidates` is retrieval's (ADR-0009), `no-decision` a
# batch the model left a story out of. `out-of-list` is the model answering `about` with a
# number naming none of the offered films; the spec's table predates it, and it is excluded
# with these because it names no film and is not a judgement that the story has none.
_NO_MODEL_VERDICT_NOTES = frozenset({"no-candidates", "no-decision", "out-of-list"})

NO_MODEL_VERDICT = "no model verdict"
CLUSTER_STAGE = "cluster stage nulled the model's link"
ADMIN_UNLINK = "an admin unlinked the model's link"
UNRECOGNIZED = "unrecognized stored state"


@dataclass(frozen=True)
class ModelVerdict:
    """The verdict the model gave a story, as production stored it."""

    outcome: Outcome
    film_id: UUID | None  # set only when outcome == "link"
    note: str | None
    confidence: float | None


@dataclass(frozen=True)
class Excluded:
    """A story with no scoreable model verdict: counted and reported, never scored.

    `family` groups notes that differ only in their suffix (`stale-stage:*`), so the report
    has one line per reason rather than one per event type."""

    family: str
    why: str


def _note_family(note: str) -> tuple[str, str]:
    """`note` split at its first colon: the family and the family as reported.

    `not-news:interview-quote` is the family `not-news`; `stale-stage:casting` is reported as
    `stale-stage:*`, the spelling the spec's table uses."""
    head, sep, _ = note.partition(":")
    return head, f"{head}:*" if sep else head


def model_verdict(
    link_status: str, film_id: UUID | None, link_note: str | None, confidence: float | None
) -> ModelVerdict | Excluded:
    """A stored story's model verdict, or why it has none (spec §4.3's table).

    Anything the table does not name is excluded as unrecognized rather than guessed at: a
    new note scored as a rejection would move the gate numbers with nothing on the report to
    say why."""
    if link_status == "pending":
        return Excluded(family="pending", why=NO_MODEL_VERDICT)
    if link_status == "linked":
        if film_id is None:
            return Excluded(family="linked without a film", why=UNRECOGNIZED)
        return ModelVerdict(outcome="link", film_id=film_id, note=None, confidence=confidence)
    if link_status != "rejected" or link_note is None:
        return Excluded(family=f"{link_status} / {link_note}", why=UNRECOGNIZED)

    head, family = _note_family(link_note)
    if head in _MODEL_REJECTION_NOTES:
        return ModelVerdict(outcome="reject", film_id=None, note=link_note, confidence=confidence)
    if head in _CLUSTER_STAGE_NOTES:
        return Excluded(family=family, why=CLUSTER_STAGE)
    if link_note == ADMIN_UNLINK_NOTE:
        return Excluded(family=link_note, why=ADMIN_UNLINK)
    if link_note in _NO_MODEL_VERDICT_NOTES:
        return Excluded(family=link_note, why=NO_MODEL_VERDICT)
    if head == RULE_REJECT_NOTE:
        # A rule rejection with the reject side `on` (NEU-2956): the model never saw it.
        return Excluded(family=family, why=NO_MODEL_VERDICT)
    return Excluded(family=link_note, why=UNRECOGNIZED)


# --- Scoring (spec §4.4) -------------------------------------------------------------------


@dataclass(frozen=True)
class Measured:
    """One story's two verdicts: what the rule decided, and what the model decided."""

    story_id: UUID
    rule: RuleVerdict
    model: ModelVerdict


@dataclass(frozen=True)
class Ruling:
    """A hand ruling on one disagreement, as `rulings.json` carries it (spec §4.5).

    `identity_film_id` says which film a story is about when its truth is a rejection on news
    value; on a link it is the linked film whatever the file says."""

    story_id: UUID
    truth: Outcome
    film_id: UUID | None
    identity_film_id: UUID | None
    note: str | None


@dataclass(frozen=True)
class Truth:
    """What a story's verdict should have been: the model's, unless a ruling overruled it.

    `identity_film_id` is the film the story is about, whatever its news value. A model
    rejection does not record one — the model's `mention` and `not-news` name a film the
    stored row has lost — so only a ruling can supply it."""

    outcome: Outcome
    film_id: UUID | None
    identity_film_id: UUID | None


def truth_for(model: ModelVerdict, ruling: Ruling | None) -> Truth:
    if ruling is not None:
        if ruling.truth == "link":
            return Truth("link", ruling.film_id, ruling.film_id)
        return Truth("reject", None, ruling.identity_film_id)
    if model.outcome == "link":
        return Truth("link", model.film_id, model.film_id)
    return Truth("reject", None, None)


def is_disagreement(rule: RuleVerdict, model: ModelVerdict) -> bool:
    """True when the rule decided and the model answered otherwise, in outcome or in film.

    An undecided story is never a disagreement: the rule declined it, and the model decides
    it as it does today."""
    if rule.outcome == "undecided":
        return False
    return rule.outcome != model.outcome or rule.film_id != model.film_id


@dataclass(frozen=True)
class Ratio:
    numerator: int
    denominator: int

    @property
    def value(self) -> float | None:
        return self.numerator / self.denominator if self.denominator else None

    def __str__(self) -> str:
        value = self.value
        shown = f"{value:.3f}" if value is not None else "—"
        return f"{shown} ({self.numerator}/{self.denominator})"


@dataclass(frozen=True)
class Figures:
    """The six figures of spec §4.4, each kept as its numerator and denominator.

    Four are gated (`BARS`); identity precision and the decided share are reported. The
    decided share is the project's own question — how many verdicts a rule can reach — and is
    what the coverages are a breakdown of."""

    link_survival: Ratio
    reject_coverage: Ratio
    identity_precision: Ratio
    full_precision: Ratio
    link_coverage: Ratio
    decided: Ratio


def figures(pairs: Iterable[tuple[RuleVerdict, Truth]]) -> Figures:
    """Score rule verdicts against their truths."""
    stories = decided = true_links = true_rejections = 0
    links_rejected = rejections_rejected = rule_links = 0
    identity_right = full_right = links_linked = 0
    for rule, truth in pairs:
        stories += 1
        decided += rule.outcome != "undecided"
        if truth.outcome == "link":
            true_links += 1
            links_rejected += rule.outcome == "reject"
            links_linked += rule.outcome == "link" and rule.film_id == truth.film_id
        else:
            true_rejections += 1
            rejections_rejected += rule.outcome == "reject"
        if rule.outcome == "link":
            rule_links += 1
            identity_right += rule.film_id == truth.identity_film_id
            full_right += truth.outcome == "link" and rule.film_id == truth.film_id
    return Figures(
        link_survival=Ratio(true_links - links_rejected, true_links),
        reject_coverage=Ratio(rejections_rejected, true_rejections),
        identity_precision=Ratio(identity_right, rule_links),
        full_precision=Ratio(full_right, rule_links),
        link_coverage=Ratio(links_linked, true_links),
        decided=Ratio(decided, stories),
    )


def score(measured: Iterable[Measured], rulings: Mapping[UUID, Ruling]) -> Figures:
    """The figures over production stories, each truth adjudicated where a ruling exists."""
    return figures((m.rule, truth_for(m.model, rulings.get(m.story_id))) for m in measured)


# The gated figures and their bars (spec §4.4, RV-8).
REJECT_BARS: Mapping[str, float] = {"link_survival": 0.99, "reject_coverage": 0.50}
BARS: Mapping[str, float] = {
    **REJECT_BARS,
    "full_precision": 0.98,
    "link_coverage": 0.50,
}


# --- Rulings (spec §4.5) ----------------------------------------------------------------


@dataclass(frozen=True)
class Rulings:
    """`rulings.json`, as the review page downloads it (M1 shared contracts)."""

    window: str | None
    rule_commit: str | None
    rulings: Mapping[UUID, Ruling]
    # `{story_id, decidable_with_spans, note}` per sampled undecided story (spec §4.6).
    undecided_sample: tuple[Mapping[str, Any], ...] = ()


def _uuid(raw: object) -> UUID | None:
    return UUID(str(raw)) if raw else None


def parse_rulings(data: Mapping[str, Any]) -> Rulings:
    rulings: dict[UUID, Ruling] = {}
    for row in data.get("rulings") or []:
        story_id = UUID(str(row["story_id"]))
        truth = row["truth"]
        if truth not in ("link", "reject"):
            raise ValueError(f"ruling for {story_id}: truth must be 'link' or 'reject'")
        film_id = _uuid(row.get("film_id"))
        if truth == "link" and film_id is None:
            raise ValueError(f"ruling for {story_id}: a 'link' truth needs a film_id")
        rulings[story_id] = Ruling(
            story_id=story_id,
            truth=truth,
            film_id=film_id if truth == "link" else None,
            identity_film_id=_uuid(row.get("identity_film_id")),
            note=row.get("note"),
        )
    return Rulings(
        window=data.get("window"),
        rule_commit=data.get("rule_commit"),
        rulings=rulings,
        undecided_sample=tuple(data.get("undecided_sample") or ()),
    )


# --- Exports (M1 shared contracts) --------------------------------------------------------


@dataclass(frozen=True)
class ScoredStory:
    """A scored story with what the review page shows of it.

    `candidates` are the films the page offers as rulings: in the M1 replay, the set the
    replay selected; in shadow, the films either verdict names, because the stored row does
    not keep the set the model was offered."""

    measured: Measured
    headline: str
    dek: str
    source: str
    url: str
    fetched_at: datetime
    candidates: tuple[IndexedFilm, ...]


def export_row(row: ScoredStory, tmdb_by_film_id: Mapping[UUID, int]) -> dict[str, Any]:
    """One story in the shape `disagreements.json` and `undecided_sample.json` share."""
    rule, model = row.measured.rule, row.measured.model
    return {
        "story_id": str(row.measured.story_id),
        "headline": row.headline,
        "dek": row.dek,
        "source": row.source,
        "url": row.url,
        "fetched_at": row.fetched_at.isoformat(),
        "candidates": [
            {
                "film_id": str(film.film_id),
                "tmdb_id": tmdb_by_film_id.get(film.film_id),
                "title": film.title,
                "year": film.year,
                "director": film.director,
                "cast": list(film.cast),
            }
            for film in row.candidates
        ],
        "rule": {
            "outcome": rule.outcome,
            "film_id": str(rule.film_id) if rule.film_id else None,
            "rule": rule.rule,
            "evidence": rule.evidence,
        },
        "model": {
            "outcome": model.outcome,
            "film_id": str(model.film_id) if model.film_id else None,
            "note": model.note,
            "confidence": model.confidence,
        },
    }


# --- The report ---------------------------------------------------------------------------

_FIGURE_ROWS = (
    ("reject", "link survival", "link_survival"),
    ("reject", "coverage", "reject_coverage"),
    ("link", "identity precision", "identity_precision"),
    ("link", "full precision", "full_precision"),
    ("link", "coverage", "link_coverage"),
    ("—", "decided share", "decided"),
)


def format_figures(result: Figures, bars: Mapping[str, float] = BARS) -> str:
    """The six figures as a table, each gated figure in `bars` checked against its bar."""
    lines = ["| side | figure | value | bar |", "|---|---|---|---|"]
    for side, label, name in _FIGURE_ROWS:
        ratio: Ratio = getattr(result, name)
        bar = bars.get(name)
        if bar is None:
            verdict = "reported"
        elif ratio.value is None:
            verdict = f"≥ {bar:.2f} — no denominator"
        else:
            verdict = f"≥ {bar:.2f} {'✓' if ratio.value >= bar else '✗'}"
        lines.append(f"| {side} | {label} | {ratio} | {verdict} |")
    return "\n".join(lines)


def format_confusion(measured: Sequence[Measured]) -> str:
    """The rule's outcome against the model's, with the film mismatches among the links."""
    cells = Counter((m.rule.outcome, m.model.outcome) for m in measured)
    other_film = sum(
        1
        for m in measured
        if m.rule.outcome == "link"
        and m.model.outcome == "link"
        and m.rule.film_id != m.model.film_id
    )
    lines = [
        "| rule \\ model | link | reject | total |",
        "|---|---|---|---|",
    ]
    for outcome in ("link", "reject", "undecided"):
        link, reject = cells[(outcome, "link")], cells[(outcome, "reject")]
        lines.append(f"| {outcome} | {link} | {reject} | {link + reject} |")
    model_links = sum(v for (_, m), v in cells.items() if m == "link")
    model_rejects = sum(v for (_, m), v in cells.items() if m == "reject")
    lines.append(f"| total | {model_links} | {model_rejects} | {len(measured)} |")
    lines.append("")
    lines.append(
        f"Of the {cells[('link', 'link')]} stories both linked, **{other_film}** named a "
        "different film."
    )
    return "\n".join(lines)


def format_excluded(excluded: Counter[tuple[str, str]]) -> str:
    if not excluded:
        return "None."
    lines = ["| why | stored note | stories |", "|---|---|---|"]
    for (why, family), count in sorted(excluded.items(), key=lambda kv: (kv[0][0], -kv[1])):
        lines.append(f"| {why} | `{family}` | {count} |")
    lines.append(f"| **total** | | **{sum(excluded.values())}** |")
    return "\n".join(lines)


def format_rules_fired(measured: Sequence[Measured]) -> str:
    fired = Counter((m.rule.outcome, m.rule.rule) for m in measured)
    lines = ["| outcome | rule | stories |", "|---|---|---|"]
    for (outcome, rule), count in sorted(fired.items()):
        lines.append(f"| {outcome} | `{rule}` | {count} |")
    return "\n".join(lines)


def format_rulings(rulings: Rulings | None, disagreements: Sequence[Measured]) -> str:
    if rulings is None:
        return (
            "No `--rulings`: **the model verdict is the truth** for every story. These figures "
            "are unadjudicated and cannot gate (spec §4.4)."
        )
    unruled = sum(1 for m in disagreements if m.story_id not in rulings.rulings)
    lines = [
        f"Rulings: window `{rulings.window}`, rule commit `{rulings.rule_commit}`, "
        f"{len(rulings.rulings)} rulings. The truth is the ruling where one exists, else the "
        "model verdict.",
    ]
    if unruled:
        lines.append(
            f"\n**{unruled} of {len(disagreements)} disagreements have no ruling.** Every "
            "disagreement needs one before these figures can gate (RV-7)."
        )
    if rulings.undecided_sample:
        decidable = sum(1 for r in rulings.undecided_sample if r.get("decidable_with_spans"))
        lines.append(
            f"\nUndecided sample: **{decidable} of {len(rulings.undecided_sample)}** would "
            "become decidable with person and organisation spans. The NER milestone opens at "
            "25 or more (RV-13)."
        )
    return "\n".join(lines)
