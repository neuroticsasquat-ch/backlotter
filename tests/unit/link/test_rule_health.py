"""The per-run rule-verdict tally (NEU-2953, rule-verdicts spec §4.9)."""

from dataclasses import asdict
from uuid import uuid4

from upmovies.link.rule import (
    RULE_NO_CREDIBLE_MENTION,
    RULE_NONE,
    RULE_QUOTED_TITLE_PERSON,
    RuleVerdict,
)
from upmovies.link.rule_health import RuleVerdictTally, audit_breach

_FILM_A = uuid4()
_FILM_B = uuid4()


def _reject() -> RuleVerdict:
    return RuleVerdict(outcome="reject", film_id=None, rule=RULE_NO_CREDIBLE_MENTION)


def _link(film_id) -> RuleVerdict:
    return RuleVerdict(outcome="link", film_id=film_id, rule=RULE_QUOTED_TITLE_PERSON)


def _undecided() -> RuleVerdict:
    return RuleVerdict(outcome="undecided", film_id=None, rule=RULE_NONE)


def test_a_mix_of_verdicts_lands_in_every_count():
    tally = RuleVerdictTally()
    for rule, model_film_id in [
        (_reject(), None),  # reject, model rejected: agree
        (_reject(), None),  # agree
        (_reject(), _FILM_A),  # reject, model linked: disagree
        (_link(_FILM_A), _FILM_A),  # link, model linked the same film: agree
        (_link(_FILM_A), _FILM_B),  # link, model linked another film: disagree
        (_link(_FILM_B), None),  # link, model rejected: disagree
        (_undecided(), _FILM_A),  # no rule outcome: on neither side
        (_undecided(), None),
    ]:
        tally.add(rule, model_film_id=model_film_id)

    assert asdict(tally) == {
        "stories_seen": 8,
        "rule_links": 3,
        "rule_rejections": 3,
        "undecided": 2,
        "reject_agree": 2,
        "reject_disagree": 1,
        "link_agree": 1,
        "link_disagree": 2,
        "audited": 0,
        "audit_agree": 0,
    }


def test_a_story_the_model_gave_no_answer_for_counts_on_neither_side_of_agreement():
    tally = RuleVerdictTally()
    tally.add(_reject(), model_film_id=None, model_answered=False)
    tally.add(_link(_FILM_A), model_film_id=None, model_answered=False)

    assert (tally.stories_seen, tally.rule_rejections, tally.rule_links) == (2, 1, 1)
    assert (tally.reject_agree, tally.reject_disagree) == (0, 0)
    assert (tally.link_agree, tally.link_disagree) == (0, 0)


def test_an_empty_tally_is_all_zeros():
    assert set(asdict(RuleVerdictTally()).values()) == {0}


class TestAuditTally:
    """The audit sample's counts (NEU-2957): agreement as for shadow, and an audit the model
    returned no answer for counted nowhere."""

    def test_an_audit_the_model_also_rejected_agrees(self):
        tally = RuleVerdictTally()
        tally.add_audit(model_film_id=None)
        assert (tally.audited, tally.audit_agree) == (1, 1)

    def test_an_audit_the_model_linked_disagrees(self):
        tally = RuleVerdictTally()
        tally.add_audit(model_film_id=_FILM_A)
        assert (tally.audited, tally.audit_agree) == (1, 0)

    def test_an_audit_the_model_did_not_answer_is_not_counted(self):
        tally = RuleVerdictTally()
        tally.add_audit(model_film_id=None, model_answered=False)
        assert (tally.audited, tally.audit_agree) == (0, 0)

    def test_an_audit_leaves_the_rule_side_counts_alone(self):
        tally = RuleVerdictTally()
        tally.add(_reject(), model_film_id=None, model_answered=False)
        tally.add_audit(model_film_id=_FILM_A)
        assert (tally.rule_rejections, tally.reject_agree, tally.reject_disagree) == (1, 0, 0)


class TestAuditBreach:
    """The breach decision over the trailing window (rule-verdicts spec §4.9): pure, soft below
    0.97, hard below 0.90, and silent under the minimum audited count."""

    def test_below_the_minimum_count_nothing_fires_however_low_agreement_is(self):
        assert audit_breach(49, 0, min_audited=50) is None

    def test_no_audits_is_no_breach_even_with_no_minimum(self):
        assert audit_breach(0, 0, min_audited=0) is None

    def test_healthy_agreement_is_no_breach(self):
        assert audit_breach(100, 97) is None

    def test_between_soft_and_hard_is_a_soft_breach(self):
        breach = audit_breach(100, 95)
        assert breach is not None
        assert breach.level == "soft"
        assert "95/100" in breach.message and "soft floor" in breach.message

    def test_below_hard_is_a_hard_breach(self):
        breach = audit_breach(100, 89)
        assert breach is not None
        assert breach.level == "hard"
        assert "89/100" in breach.message and "hard floor" in breach.message

    def test_exactly_at_a_floor_is_not_under_it(self):
        assert audit_breach(100, 90, soft=0.90, hard=0.90) is None

    def test_a_floor_of_zero_disarms_its_tier(self):
        assert audit_breach(100, 0, soft=0.0, hard=0.0) is None
        breach = audit_breach(100, 0, hard=0.0)
        assert breach is not None and breach.level == "soft"
