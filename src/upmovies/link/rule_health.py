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
only: nothing acts on a rule link. They stay on the row to keep the reading complete."""

from dataclasses import dataclass
from uuid import UUID

from upmovies.link.rule import RuleVerdict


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
    # The audit sample (NEU-2957) has not landed: both stay 0 until it does.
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
