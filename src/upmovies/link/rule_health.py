"""The per-run rule-verdict tally: how many stories the rule decided, and how often it agreed
with the model (rule-verdicts spec §4.9, NEU-2953). Pure — no I/O.

The link pipeline folds one story in per rule verdict and writes the totals as the run's
`ingest.run_rule_verdict_health` row, beside `run_retrieval_health`. With
`LINK_RULE_REJECT_MODE=shadow` the verdicts are otherwise spread across story rows, so this
row is what lets a shadow period be read at a glance, and what the hard breach in M3 reads
inside the run.

**Counted over the stories the rule ran on**: every story with a candidate set whose
verdict `decide` returned. A zero-candidate rejection is a rule rejection too, but it is not
counted here: the rule decides it trivially, no model ever sees it, and retrieval health
already counts it. A story whose rule call raised has no verdict and is not counted.

**Agreement is counted over stories that have both a rule outcome and a model verdict.** A
rule rejection agrees when the model rejected the story; a rule link agrees when the model
linked the same film. An undecided story has no rule outcome, so it counts on neither side.
Nor does a story the model returned no answer for (`no-decision`): it is stored as the
model's rejection, but the model did not judge it, and counting it would inflate reject-side
agreement whenever the model drops stories.

**One mode only.** ADR-0033 closed the link side, so the link-side counts are information
only: nothing acts on a rule link. They stay on the row to keep the reading complete.

**The audit sample** (NEU-2957). With the reject side `on`, no model sees a rule rejection, so
nothing would compare the rule with the model any more. Each run therefore sends a random share
of its rule rejections to the model anyway. The rule verdict stands; the model's answer is
stored under `link_rule.audit` and folded in here as `audited` and `audit_agree`, with agreement
defined as for shadow: an audit agrees when the model rejected the story, and one the model
returned no answer for is not counted at all. `audit_breach` reads those two counts summed over
the trailing `AUDIT_WINDOW` of health rows, and is the collapse detector for a rule that drifts
as the catalog and the story mix change."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID

from upmovies.link.rule import RuleVerdict

# The audit sample's defaults (rule-verdicts spec §4.9, RV-11). `config` repeats them as the
# `LINK_RULE_AUDIT_*` settings' defaults, pinned against these by `tests/unit/test_config.py`.
#
# 5% of a day's rule rejections is about a dozen stories, which is why agreement is read over a
# trailing week rather than per run, and why neither breach fires under `AUDIT_MIN_AUDITED`.
AUDIT_RATE = 0.05
AUDIT_SOFT = 0.97
AUDIT_HARD = 0.90
AUDIT_MIN_AUDITED = 50
AUDIT_WINDOW = timedelta(days=7)


@dataclass
class RuleVerdictTally:
    """The run's rule-verdict aggregates, one field per column of the health row."""

    stories_seen: int = 0
    rule_links: int = 0
    rule_rejections: int = 0
    undecided: int = 0
    reject_agree: int = 0
    reject_disagree: int = 0
    link_agree: int = 0
    link_disagree: int = 0
    # The audit sample (NEU-2957): rule rejections the model also judged, and of those, the
    # ones it rejected too.
    audited: int = 0
    audit_agree: int = 0

    def add(
        self, rule: RuleVerdict, *, model_film_id: UUID | None, model_answered: bool = True
    ) -> None:
        """Fold one story in: the rule's verdict and the model's, given as the film the model
        linked the story to, or None when the model rejected it. `model_answered` is False
        when the model gave no answer for the story, which leaves it out of agreement."""
        self.stories_seen += 1
        if rule.outcome == "reject":
            self.rule_rejections += 1
            if not model_answered:
                pass
            elif model_film_id is None:
                self.reject_agree += 1
            else:
                self.reject_disagree += 1
        elif rule.outcome == "link":
            self.rule_links += 1
            # A link to a different film is a disagreement, not half an agreement: the rule
            # named the wrong film.
            if not model_answered:
                pass
            elif model_film_id is not None and model_film_id == rule.film_id:
                self.link_agree += 1
            else:
                self.link_disagree += 1
        else:
            self.undecided += 1

    def add_audit(self, *, model_film_id: UUID | None, model_answered: bool = True) -> None:
        """Fold in one audited rule rejection: the film the model linked it to, or None when
        the model rejected it too. The rejection itself is already counted by `add`. An audit
        the model returned no answer for is not counted, so it cannot pass for a disagreement."""
        if not model_answered:
            return
        self.audited += 1
        if model_film_id is None:
            self.audit_agree += 1


@dataclass(frozen=True)
class AuditBreach:
    """A breach of the audit's agreement floors. `hard` finalizes the run `failed`; `soft` is
    a warning log line."""

    level: Literal["soft", "hard"]
    message: str


def audit_breach(
    audited: int,
    audit_agree: int,
    *,
    soft: float = AUDIT_SOFT,
    hard: float = AUDIT_HARD,
    min_audited: int = AUDIT_MIN_AUDITED,
) -> AuditBreach | None:
    """Judge the audit's agreement over the trailing window, or None when it is healthy.

    Pure, and kept apart from the health row's write, as `retrieval.health.hard_breach_error`
    is: the caller sums the window and joins a hard breach's message into the run's `error`.

    Agreement is `audit_agree / audited`. Below `min_audited` it is noise and is never read.
    Both floors are the lowest *acceptable* agreement, so a value of 0 disarms its tier from
    env without a deploy. The hard tier is checked first, so a hard breach is never reported
    as a soft one."""
    if audited <= 0 or audited < min_audited:
        return None
    agreement = audit_agree / audited
    reading = (
        f"rule audit agreement {audit_agree}/{audited} ({agreement:.1%}) "
        f"over {AUDIT_WINDOW.days} days"
    )
    if agreement < hard:
        return AuditBreach("hard", f"{reading}, under the {hard:.1%} hard floor")
    if agreement < soft:
        return AuditBreach("soft", f"{reading}, under the {soft:.1%} soft floor")
    return None
