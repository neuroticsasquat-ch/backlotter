"""The link rule as M1 tuning froze it (NEU-2949): each rule and each kind of credible
mention, firing and not firing."""

from uuid import uuid4

from upmovies.link.retrieval.index import IndexedFilm, indexed_film
from upmovies.link.retrieval.select import DEFAULT_CANDIDATE_LIMIT, CandidateSet, ScoredCandidate
from upmovies.link.rule import RuleVerdict, as_record, decide


def _film(title: str, **kwargs) -> IndexedFilm:
    return indexed_film(film_id=uuid4(), title=title, **kwargs)


def _candidates(*films: IndexedFilm, limit: int = DEFAULT_CANDIDATE_LIMIT) -> CandidateSet:
    # The rule never reads scores, so every candidate is offered at the floor.
    return CandidateSet(
        scored=tuple(ScoredCandidate(film=f, score=0.5) for f in films), limit=limit
    )


def _mention(got: RuleVerdict, film: IndexedFilm) -> dict[str, str]:
    """The undecided verdict's evidence for one candidate, without its id."""
    for m in got.evidence["mentions"]:
        if m["film_id"] == str(film.film_id):
            return {k: v for k, v in m.items() if k != "film_id"}
    return {}


HEAT = dict(director="Michael Mann", cast=("Adam Driver",))


class TestNoCandidates:
    def test_an_empty_candidate_set_is_the_zero_candidate_rejection(self):
        got = decide("Anything at all", "", _candidates())
        assert got == RuleVerdict(outcome="reject", film_id=None, rule="no-candidates")

    def test_a_candidate_set_is_not_the_zero_candidate_rejection(self):
        got = decide("Anything at all", "", _candidates(_film("Heat 2")))
        assert got.rule != "no-candidates"


class TestQuotedTitlePlusPerson:
    def test_a_quoted_title_and_a_person_on_one_candidate_links_with_its_evidence(self):
        heat = _film("Heat 2", **HEAT)
        other = _film("Collateral Damage")
        got = decide(
            "Adam Driver Boards Michael Mann’s ‘Heat 2’", "The sequel shoots in spring.",
            _candidates(heat, other),
        )  # fmt: skip
        assert got == RuleVerdict(
            outcome="link",
            film_id=heat.film_id,
            rule="quoted-title+person",
            evidence={"title": "Heat 2", "person": "Michael Mann"},
        )

    def test_quotes_in_the_dek_count_and_entities_are_decoded(self):
        film = _film("Weapons", director="Zach Cregger", cast=("Josh Brolin",))
        got = decide(
            "Horror slate grows",
            "<p>Josh Brolin joins &#8220;Weapons&#8221; at New Line</p>",
            _candidates(film),
        )
        assert (got.outcome, got.evidence) == (
            "link",
            {"title": "Weapons", "person": "Josh Brolin"},
        )

    def test_an_original_or_alternative_title_quoted_links(self):
        film = _film(
            "The Sprinter",
            original_title="Coureur Solitaire",
            alternative_titles=("Lone Runner",),
            director="Agnès Varda",
        )
        got = decide("Agnès Varda wraps ‘Lone Runner’", "", _candidates(film))
        assert got.evidence["title"] == "Lone Runner"

    def test_either_co_director_is_a_person_match(self):
        # The index joins co-directors into one field; naming one of them is enough.
        film = _film("Everything Everywhere All at Once", director="Daniel Kwan, Daniel Scheinert")
        got = decide(
            "Daniel Scheinert on ‘Everything Everywhere All at Once’", "", _candidates(film)
        )
        assert got.evidence["person"] == "Daniel Scheinert"

    def test_a_title_named_without_quotes_does_not_link(self):
        film = _film("Heat 2", **HEAT)
        got = decide("Michael Mann sets Heat 2 shoot for spring", "", _candidates(film))
        assert got.outcome == "undecided"

    def test_a_quoted_title_without_a_person_does_not_link(self):
        film = _film("Heat 2", **HEAT)
        got = decide("‘Heat 2’ moves to a new studio", "", _candidates(film))
        assert got.outcome == "undecided"
        assert _mention(got, film) == {"quoted": "Heat 2"}

    def test_two_candidates_with_quoted_titles_do_not_link(self):
        # The sequel number drops out, so ‘Heat’ quotes both titles: the identity is
        # ambiguous.
        sequel = _film("Heat 2", director="Michael Mann")
        original = _film("Heat", director="Michael Mann")
        got = decide("Michael Mann on ‘Heat’", "", _candidates(sequel, original))
        assert (got.outcome, got.film_id) == ("undecided", None)

    def test_another_candidates_person_match_does_not_block_the_link(self):
        heat = _film("Heat 2", director="Michael Mann")
        ferrari = _film("Ferrari", director="Michael Mann")
        got = decide("Michael Mann on ‘Heat 2’", "", _candidates(heat, ferrari))
        assert (got.outcome, got.film_id) == ("link", heat.film_id)


class TestNewsValueVetoes:
    def test_a_headline_built_on_speech_is_vetoed_and_left_to_the_model(self):
        film = _film("Heat 2", **HEAT)
        got = decide("Adam Driver Says ‘Heat 2’ Is Mann’s Best", "", _candidates(film))
        assert (got.outcome, got.rule) == ("undecided", "none")
        assert got.evidence["news_value"] == "speech"

    def test_a_headline_about_coverage_is_vetoed(self):
        film = _film("Heat 2", **HEAT)
        got = decide("‘Heat 2’ Review: Michael Mann Returns", "", _candidates(film))
        assert got.evidence["news_value"] == "coverage"

    def test_production_news_is_not_vetoed(self):
        film = _film("Heat 2", **HEAT)
        got = decide("Adam Driver Boards ‘Heat 2’", "", _candidates(film))
        assert got.outcome == "link"
        assert "news_value" not in got.evidence

    def test_a_veto_word_inside_another_word_does_not_veto(self):
        # `says` is a word, not a substring: "Essays" is not speech.
        film = _film("Heat 2", **HEAT)
        got = decide("Adam Driver Essays a Role in ‘Heat 2’", "", _candidates(film))
        assert got.outcome == "link"


class TestNoCredibleMention:
    def test_no_mention_of_any_kind_is_a_rule_rejection(self):
        film = _film("Heat 2", **HEAT)
        got = decide("A quiet weekend at the movies", "Holdovers lead.", _candidates(film))
        assert got == RuleVerdict(
            outcome="reject",
            film_id=None,
            rule="no-credible-mention",
            evidence={"candidates": 1, "discounted": []},
        )

    def test_a_bare_one_token_title_is_discounted_and_named_in_the_evidence(self):
        # "After" is in every other title-case headline: alone, it says nothing.
        after = _film("After")
        got = decide("Fans Revolt After Season 3 Finale", "The show ended.", _candidates(after))
        assert got.rule == "no-credible-mention"
        assert got.evidence["discounted"] == [{"film_id": str(after.film_id), "title": "After"}]

    def test_any_credible_mention_blocks_the_rejection(self):
        film = _film("Heat 2", **HEAT)
        got = decide("Michael Mann talks about his next project", "", _candidates(film))
        assert got.outcome == "undecided"
        assert _mention(got, film) == {"person": "Michael Mann"}

    def test_only_offered_candidates_are_read(self):
        # The model is shown the set under the cap; a film the cap discarded is not
        # something the rule may match on either.
        offered = _film("Ferrari")
        discarded = _film("Heat 2", director="Michael Mann")
        got = decide("Michael Mann's Heat 2", "", _candidates(offered, discarded, limit=1))
        assert got.rule == "no-credible-mention"


class TestTitle:
    def test_a_title_of_two_tokens_is_credible(self):
        film = _film("Fire and Ash")
        got = decide("Crews Finish Fire and Ash Reshoots", "", _candidates(film))
        assert _mention(got, film) == {"title": "Fire and Ash"}

    def test_matching_ignores_case_and_punctuation(self):
        film = _film("Avatar: Fire and Ash")
        got = decide("avatar fire & ash", "", _candidates(film))
        assert _mention(got, film)["title"] == "Avatar: Fire and Ash"

    def test_title_tokens_scattered_through_the_text_do_not_match(self):
        film = _film("Fire and Ash")
        got = decide("Fire crews clear ash from the set", "", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_title_tokens_in_the_wrong_order_do_not_match(self):
        film = _film("Fire and Ash")
        got = decide("Ash and fire: a set report", "", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_run_does_not_cross_from_headline_into_dek(self):
        film = _film("Fire and Ash")
        got = decide("Crews fight the fire", "Ash covers the lot", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_title_in_a_link_url_counts_as_the_model_is_shown_it(self):
        film = _film("Fire and Ash")
        dek = '<p>Read more.</p> <a href="https://example.com/fire-and-ash-shoot">here</a>'
        got = decide("Set report", dek, _candidates(film))
        assert _mention(got, film) == {"title": "Fire and Ash"}


class TestQuoted:
    def test_a_quoted_one_token_title_is_credible(self):
        film = _film("Weapons")
        got = decide("New Line Dates ‘Weapons’", "", _candidates(film))
        assert _mention(got, film) == {"quoted": "Weapons"}

    def test_an_apostrophe_inside_a_curly_quote_stays_in_the_span(self):
        film = _film("Traveller's Hell")
        got = decide("Thriller ‘Traveller’s Hell’ readies release", "", _candidates(film))
        assert _mention(got, film)["quoted"] == "Traveller's Hell"

    def test_a_nested_single_quote_is_its_own_span(self):
        film = _film("Clayface")
        got = decide("Gunn: “Who Asked for a ‘Clayface’ Picture?”", "", _candidates(film))
        assert _mention(got, film) == {"quoted": "Clayface"}

    def test_a_quote_naming_more_than_the_title_and_one_word_does_not_quote_it(self):
        weapons = _film("Weapons")
        got = decide("‘Weapons of Mass Destruction Today’ premieres", "", _candidates(weapons))
        assert got.rule == "no-credible-mention"


class TestTitleWord:
    def test_a_film_noun_after_it_cues_a_one_token_title(self):
        film = _film("Narnia: The Magician's Nephew", alternative_titles=("Narnia",))
        got = decide("Netflix Narnia Movie Gets A Logo", "", _candidates(film))
        assert _mention(got, film)["title_word"] == "Narnia"

    def test_live_action_after_it_cues_a_one_token_title(self):
        film = _film("Tangled")
        got = decide("Tangled Live-Action Remake Wraps", "", _candidates(film))
        assert _mention(got, film) == {"title_word": "Tangled"}

    def test_a_capitalized_possessive_before_it_cues_a_hyphenated_title(self):
        film = _film("X-Men")
        got = decide("Marvel's X-Men Sets A Start Window", "", _candidates(film))
        assert _mention(got, film) == {"title_word": "X-Men"}

    def test_a_leading_article_and_a_sequel_number_are_not_needed_for_a_cue(self):
        film = _film("The Batman 2")
        got = decide("DC's Next Batman Movie Gets A Trailer", "", _candidates(film))
        assert _mention(got, film) == {"title_word": "The Batman 2"}

    def test_a_plural_film_noun_does_not_cue(self):
        film = _film("Best")
        got = decide("The Best Movies Of The Year", "", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_lowercase_word_before_a_film_noun_does_not_cue(self):
        film = _film("Hit")
        got = decide("a surprise hit movie", "", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_word_standing_alone_capitalized_in_the_dek_is_credible(self):
        film = _film("Gundam")
        got = decide(
            "Robot Epic Sets A January Date", "A huge year for Gundam fans.", _candidates(film)
        )
        assert _mention(got, film) == {"title_word": "Gundam"}

    def test_a_word_inside_a_longer_capitalized_name_is_not(self):
        film = _film("King")
        got = decide("Horror Pick", "Stephen King's novel gets a new cover.", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_month_is_never_credible_by_its_capital(self):
        film = _film("November")
        got = decide("Coming Soon", "The show returns this November.", _candidates(film))
        assert got.rule == "no-credible-mention"


class TestPlaceholder:
    def test_the_name_inside_a_placeholder_title_is_credible(self):
        film = _film("Untitled James Bond Film")
        got = decide("James Bond Will Return In March", "", _candidates(film))
        assert _mention(got, film) == {"placeholder": "james bond"}

    def test_a_placeholder_naming_only_a_kind_of_film_is_never_mentioned(self):
        film = _film("Untitled International Crime Thriller")
        got = decide("International Crime Thriller Festival Opens", "", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_placeholder_alone_in_the_set_no_longer_blocks_a_rejection(self):
        # The starting rule held back every rejection with a placeholder on offer.
        film = _film("Untitled James Bond Film")
        got = decide("Studio slate shuffled", "Release dates move.", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_one_word_placeholder_name_needs_a_quote_or_a_cue(self):
        film = _film("Untitled Barbie Sequel")
        bare = decide("A Barbie Pink Wave", "", _candidates(film))
        cued = decide("Mattel Barbie Sequel Timing", "", _candidates(film))
        assert bare.rule == "no-credible-mention"
        assert _mention(cued, film) == {"placeholder": "barbie"}


class TestFranchise:
    def test_the_part_before_a_colon_names_the_franchise(self):
        film = _film("Star Wars: Starfighter")
        got = decide("Star Wars Slate Takes A Blow", "", _candidates(film))
        assert _mention(got, film) == {"franchise": "Star Wars"}

    def test_a_one_token_head_is_not_a_franchise(self):
        film = _film("Gundam: Blazing Fist")
        got = decide("gundam kits sell out", "", _candidates(film))
        assert got.rule == "no-credible-mention"


class TestPerson:
    def test_a_billed_cast_member_is_a_person_match(self):
        film = _film("Weapons", director="Zach Cregger", cast=("Julia Garner", "Josh Brolin"))
        got = decide("Josh Brolin joins a horror film", "", _candidates(film))
        assert _mention(got, film) == {"person": "Josh Brolin"}

    def test_a_person_name_must_be_contiguous(self):
        film = _film("Heat 2", director="Michael Mann")
        got = decide("Michael Bay and Aimee Mann attend a premiere", "", _candidates(film))
        assert got.rule == "no-credible-mention"

    def test_a_name_that_tokenizes_to_nothing_never_matches(self):
        film = _film("Q", director="X")
        got = decide("Q and X walk into a bar", "", _candidates(film))
        assert got.rule == "no-credible-mention"


class TestAsRecord:
    """`news.story.link_rule`'s shape (NEU-2952, rule-verdicts spec §4.8)."""

    def test_a_rule_link_stores_its_film_as_a_string(self):
        film_id = uuid4()
        verdict = RuleVerdict(
            outcome="link",
            film_id=film_id,
            rule="quoted-title+person",
            evidence={"title": "Heat", "person": "Michael Mann"},
        )
        assert as_record(verdict) == {
            "outcome": "link",
            "film_id": str(film_id),
            "rule": "quoted-title+person",
            "evidence": {"title": "Heat", "person": "Michael Mann"},
        }

    def test_a_rejection_stores_no_film(self):
        verdict = RuleVerdict(
            outcome="reject", film_id=None, rule="no-credible-mention", evidence={"candidates": 2}
        )
        assert as_record(verdict) == {
            "outcome": "reject",
            "film_id": None,
            "rule": "no-credible-mention",
            "evidence": {"candidates": 2},
        }
