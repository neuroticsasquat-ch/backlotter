from uuid import uuid4

from upmovies.link.retrieval.index import IndexedFilm, indexed_film
from upmovies.link.retrieval.select import DEFAULT_CANDIDATE_LIMIT, CandidateSet, ScoredCandidate
from upmovies.link.rule import RuleVerdict, decide


def _film(title: str, **kwargs) -> IndexedFilm:
    return indexed_film(film_id=uuid4(), title=title, **kwargs)


def _candidates(*films: IndexedFilm, limit: int = DEFAULT_CANDIDATE_LIMIT) -> CandidateSet:
    # The rule never reads scores, so every candidate is offered at the floor.
    return CandidateSet(
        scored=tuple(ScoredCandidate(film=f, score=0.5) for f in films), limit=limit
    )


class TestRuleLink:
    def test_title_and_person_on_one_candidate_links_with_its_evidence(self):
        heat = _film("Heat 2", director="Michael Mann", cast=("Adam Driver",))
        other = _film("Collateral Damage")
        got = decide(
            "Michael Mann sets Heat 2 shoot for spring",
            "The sequel starts in Los Angeles.",
            _candidates(heat, other),
        )
        assert got == RuleVerdict(
            outcome="link",
            film_id=heat.film_id,
            rule="title+person",
            evidence={"title": "Heat 2", "person": "Michael Mann"},
        )

    def test_a_billed_cast_member_is_a_person_match(self):
        film = _film("Weapons", director="Zach Cregger", cast=("Julia Garner", "Josh Brolin"))
        got = decide("Weapons", "Josh Brolin joins the horror film", _candidates(film))
        assert (got.outcome, got.evidence) == (
            "link",
            {"title": "Weapons", "person": "Josh Brolin"},
        )

    def test_an_original_or_alternative_title_is_a_title_match(self):
        film = _film(
            "The Sprinter",
            original_title="Coureur Solitaire",
            alternative_titles=("Lone Runner",),
            director="Agnès Varda",
        )
        by_original = decide("Agnès Varda wraps Coureur Solitaire", "", _candidates(film))
        by_alternative = decide("Lone Runner trailer from Agnès Varda", "", _candidates(film))
        assert by_original.evidence["title"] == "Coureur Solitaire"
        assert by_alternative.evidence["title"] == "Lone Runner"

    def test_either_co_director_is_a_person_match(self):
        # The index joins co-directors into one field; naming one of them is enough.
        film = _film("Everything Everywhere All at Once", director="Daniel Kwan, Daniel Scheinert")
        got = decide("Daniel Scheinert on Everything Everywhere All at Once", "", _candidates(film))
        assert got.evidence == {
            "title": "Everything Everywhere All at Once",
            "person": "Daniel Scheinert",
        }

    def test_another_candidates_person_match_does_not_block_the_link(self):
        # Only a second *title* match makes the identity ambiguous; a shared director
        # on a film the story does not name leaves the one title match standing.
        heat = _film("Heat 2", director="Michael Mann")
        ferrari = _film("Ferrari", director="Michael Mann")
        got = decide("Michael Mann on Heat 2", "", _candidates(heat, ferrari))
        assert (got.outcome, got.film_id) == ("link", heat.film_id)

    def test_matching_ignores_case_and_punctuation(self):
        film = _film("Avatar: Fire and Ash", director="James Cameron")
        got = decide("JAMES CAMERON'S avatar fire & ash", "", _candidates(film))
        assert got.outcome == "link"


class TestUndecided:
    def test_two_candidates_with_title_matches_are_undecided(self):
        # "Dune" is a run inside "Dune: Part Two", so both titles are in the headline.
        sequel = _film("Dune: Part Two", director="Denis Villeneuve")
        original = _film("Dune", director="Denis Villeneuve")
        got = decide("Denis Villeneuve's Dune: Part Two opens", "", _candidates(sequel, original))
        assert (got.outcome, got.film_id, got.rule) == ("undecided", None, "none")
        assert {m["film_id"] for m in got.evidence["title_matches"]} == {
            str(sequel.film_id),
            str(original.film_id),
        }

    def test_a_title_match_without_a_person_match_is_undecided(self):
        film = _film("Heat 2", director="Michael Mann", cast=("Adam Driver",))
        got = decide("Heat 2 moves to a new studio", "", _candidates(film))
        assert got.outcome == "undecided"
        assert got.evidence["title_matches"] == [{"film_id": str(film.film_id), "title": "Heat 2"}]
        assert got.evidence["person_matches"] == []

    def test_a_person_match_without_a_title_match_blocks_a_rejection(self):
        film = _film("Heat 2", director="Michael Mann")
        got = decide("Michael Mann talks about his next project", "", _candidates(film))
        assert got.outcome == "undecided"
        assert got.evidence["person_matches"] == [
            {"film_id": str(film.film_id), "person": "Michael Mann"}
        ]

    def test_a_placeholder_title_candidate_blocks_a_rejection(self):
        untitled = _film("Untitled James Bond Film")
        got = decide("Studio slate shuffled", "Release dates move.", _candidates(untitled))
        assert got.outcome == "undecided"
        assert got.evidence["placeholder"] is True

    def test_a_one_token_title_blocks_a_rejection_but_needs_the_person_to_link(self):
        film = _film("Weapons", director="Zach Cregger")
        without_person = decide("Weapons tops the box office", "", _candidates(film))
        with_person = decide(
            "Weapons tops the box office", "Zach Cregger thanks fans", _candidates(film)
        )
        assert without_person.outcome == "undecided"
        assert (with_person.outcome, with_person.film_id) == ("link", film.film_id)


class TestRuleRejection:
    def test_no_title_and_no_person_match_is_a_rule_rejection(self):
        film = _film("Heat 2", director="Michael Mann", cast=("Adam Driver",))
        got = decide("Box office: a quiet weekend", "Holdovers lead.", _candidates(film))
        assert got == RuleVerdict(
            outcome="reject", film_id=None, rule="no-title-no-person", evidence={"candidates": 1}
        )

    def test_an_empty_candidate_set_is_the_zero_candidate_rejection(self):
        got = decide("Anything at all", "", _candidates())
        assert (got.outcome, got.rule) == ("reject", "no-candidates")

    def test_only_offered_candidates_are_read(self):
        # The model is shown the set under the cap; a film the cap discarded is not
        # something the rule may match on either.
        offered = _film("Ferrari")
        discarded = _film("Heat 2", director="Michael Mann")
        got = decide("Michael Mann's Heat 2", "", _candidates(offered, discarded, limit=1))
        assert got.outcome == "reject"


class TestContiguity:
    def test_title_tokens_scattered_through_the_text_do_not_match(self):
        # Every significant token of the title is present, but not as one run.
        film = _film("Fire and Ash")
        got = decide("Fire crews clear ash from the set", "", _candidates(film))
        assert got.outcome == "reject"

    def test_title_tokens_in_the_wrong_order_do_not_match(self):
        film = _film("Fire and Ash")
        got = decide("Ash and fire: a set report", "", _candidates(film))
        assert got.outcome == "reject"

    def test_a_person_name_must_be_contiguous(self):
        film = _film("Heat 2", director="Michael Mann")
        got = decide("Michael Bay and Aimee Mann attend a premiere", "", _candidates(film))
        assert got.outcome == "reject"

    def test_a_run_does_not_cross_from_headline_into_dek(self):
        # Headline and dek are separate texts; "… Fire" + "Ash …" is not "Fire and Ash".
        film = _film("Fire and Ash")
        got = decide("Crews fight the fire", "Ash covers the lot", _candidates(film))
        assert got.outcome == "reject"

    def test_a_name_that_tokenizes_to_nothing_never_matches(self):
        film = _film("Q", director="X")
        got = decide("Q and X walk into a bar", "", _candidates(film))
        assert got.outcome == "reject"
