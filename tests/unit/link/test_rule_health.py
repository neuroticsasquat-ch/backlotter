"""The per-run rule-verdict tally (NEU-2953, rule-verdicts spec §4.9)."""

from dataclasses import asdict
from uuid import uuid4

from upmovies.link.rule import (
    RULE_NO_CREDIBLE_MENTION,
    RULE_NONE,
    RULE_QUOTED_TITLE_PERSON,
    RuleVerdict,
)
from upmovies.link.rule_health import RuleVerdictTally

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
